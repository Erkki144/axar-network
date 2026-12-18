"""Tests on SYNTHETIC T-SQL only (no CC4000 text). Each test pins one thing the analyser must see
and, where it matters, one thing it must NOT invent."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import tsql_lineage as L  # noqa: E402

CAT = L.Catalog({
    "sale": {"id", "total", "status", "shift_id", "paid"},
    "sale_line": {"id", "sale_id", "item_id", "qty", "price", "cost"},
    "item": {"id", "name", "stock", "avg_cost"},
    "stock_move": {"id", "item_id", "qty", "kind", "ref_id"},
    "shift": {"id", "cash_total", "closed"},
    "audit": {"id", "msg", "at"},
})


def mod(sql, name="m"):
    return L.analyse(sql, CAT, name=name)


def test_comments_and_strings_do_not_create_lineage():
    m = mod("""CREATE PROCEDURE p AS
    -- UPDATE item SET stock = 0
    /* outer /* nested */ DELETE FROM sale */
    SELECT 'UPDATE shift SET closed = 1' AS txt, N'DELETE FROM audit' AS t2
    """)
    assert m.writes == {}
    assert m.name == "p"


def test_insert_with_column_list_and_select_source():
    m = mod("""CREATE PROC p AS
    INSERT INTO stock_move (item_id, qty, kind, ref_id)
    SELECT l.item_id, -l.qty, 'sale', l.sale_id FROM sale_line l WHERE l.sale_id = @id""")
    assert m.writes == {"stock_move": {"ops": {"insert"}, "cols": {"item_id", "qty", "kind", "ref_id"}, "implicit_all": False}}
    assert m.reads["sale_line"] == {"item_id", "qty", "sale_id"}


def test_insert_without_columns_marks_every_column_written():
    m = mod("CREATE PROC p AS INSERT audit VALUES (1, 'x', GETDATE())")
    assert m.writes["audit"]["implicit_all"] is True
    mdl = L.model([m], CAT)
    assert {c for (t, c) in mdl["col_writers"] if t == "audit"} == {"id", "msg", "at"}
    assert m.flags["getdate"] == 1


def test_update_alias_from_join_resolves_target_and_reads():
    m = mod("""CREATE PROCEDURE dbo.[Close Shift] AS
    UPDATE s SET s.cash_total = x.t, closed = 1
    FROM shift s JOIN (SELECT shift_id, SUM(total) t FROM sale GROUP BY shift_id) x ON x.shift_id = s.id
    WHERE s.id = @shift""")
    assert m.name == "close shift"
    assert set(m.writes) == {"shift"}
    assert m.writes["shift"]["cols"] == {"cash_total", "closed"}
    assert "sale" in m.reads and {"shift_id", "total"} <= m.reads["sale"]
    assert "id" in m.reads["shift"]
    # the SET targets are writes, not reads
    assert "cash_total" not in m.reads["shift"]


def test_compound_assignment_counts_as_write():
    m = mod("CREATE PROC p AS UPDATE item SET stock -= @q, avg_cost = avg_cost WHERE id = @i")
    assert m.writes["item"]["cols"] == {"stock", "avg_cost"}
    assert "avg_cost" in m.reads["item"] and "id" in m.reads["item"]


def test_delete_forms():
    m = mod("""CREATE PROC p AS
    DELETE FROM audit WHERE at < @d
    DELETE l FROM sale_line l JOIN sale s ON s.id = l.sale_id WHERE s.status = 9
    TRUNCATE TABLE stock_move""")
    assert m.writes["audit"]["ops"] == {"delete"}
    assert m.writes["sale_line"]["ops"] == {"delete"}
    assert "sale" not in m.writes and m.reads["sale"] >= {"id", "status"}
    assert m.writes["stock_move"]["ops"] == {"delete"}


def test_merge_actions():
    m = mod("""CREATE PROC p AS
    MERGE item AS t USING (SELECT item_id, SUM(qty) q FROM stock_move GROUP BY item_id) s ON t.id = s.item_id
    WHEN MATCHED THEN UPDATE SET t.stock = s.q
    WHEN NOT MATCHED BY TARGET THEN INSERT (id, stock) VALUES (s.item_id, s.q)
    WHEN NOT MATCHED BY SOURCE THEN DELETE;""")
    assert m.writes["item"]["ops"] == {"update", "insert", "delete"}
    assert m.writes["item"]["cols"] == {"stock", "id"}
    assert m.flags["merge"] == 1


def test_trigger_header_pseudo_tables_and_update_guard():
    m = mod("""CREATE TRIGGER trg_line ON dbo.sale_line AFTER INSERT, UPDATE AS
    BEGIN
      IF UPDATE(qty)
        UPDATE i SET i.stock = i.stock - x.qty FROM item i JOIN inserted x ON x.item_id = i.id
    END""")
    assert (m.kind, m.parent, m.events) == ("trigger", "sale_line", {"insert", "update"})
    assert m.update_guards == {"qty"}
    assert m.writes["item"]["cols"] == {"stock"}
    assert m.reads["sale_line"] >= {"qty", "item_id"}  # inserted.* is the parent table's new row
    assert "update" not in {t for t in m.writes if t == "sale_line"}


def test_instead_of_trigger():
    m = mod("CREATE TRIGGER t ON sale INSTEAD OF DELETE AS UPDATE sale SET status = 9 FROM sale JOIN deleted d ON d.id = sale.id")
    assert m.instead_of and m.events == {"delete"}
    assert m.writes["sale"]["ops"] == {"update"}


def test_calls_dynamic_sql_and_flags():
    m = mod("""CREATE PROC p AS
    SET XACT_ABORT ON
    BEGIN TRY
      BEGIN TRAN
      EXEC dbo.post_sale @id
      EXEC @rc = recalc_item @item
      EXEC (@sql)
      EXEC sp_executesql @sql
      SELECT * FROM dbo.fn_lines(@id)
      IF @@ERROR <> 0 ROLLBACK
      COMMIT
    END TRY
    BEGIN CATCH
      IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION
      RAISERROR('x', 16, 1)
    END CATCH""")
    assert m.calls == {"post_sale", "recalc_item", "fn_lines"}
    assert m.flags["dynamic_sql"] == 2
    assert m.flags["try_catch"] == 1 and m.flags["begin_tran"] == 1 and m.flags["xact_abort"] == 1
    assert m.flags["rollback"] == 2 and m.flags["commit"] == 1 and m.flags["raiserror"] == 1
    assert m.flags["error_check"] == 2


def test_lock_hints_cursor_temp_tables_identity():
    m = mod("""CREATE PROC p AS
    DECLARE c CURSOR FOR SELECT id FROM item WITH (NOLOCK)
    SELECT id INTO #tmp FROM sale WITH (UPDLOCK, HOLDLOCK) WHERE status = 1
    INSERT INTO #tmp2 (id) VALUES (1)
    INSERT INTO audit (msg) VALUES ('x')
    SET @n = @@IDENTITY""")
    assert m.lock_hints == {"nolock", "updlock", "holdlock"}
    assert m.flags["cursor"] == 1 and m.flags["identity_global"] == 1
    assert m.temp_tables == {"#tmp", "#tmp2"}
    assert set(m.writes) == {"audit"}


def test_ambiguous_unqualified_column_is_counted_not_guessed():
    m = mod("CREATE PROC p AS SELECT qty FROM sale_line JOIN stock_move ON stock_move.item_id = sale_line.item_id")
    assert "qty" not in m.reads["sale_line"] and "qty" not in m.reads["stock_move"]
    assert m.unresolved_columns == 1


def test_select_into_real_table_is_an_insert():
    m = mod("CREATE PROC p AS SELECT id, msg INTO audit FROM audit WHERE 1 = 0")
    assert m.writes["audit"]["ops"] == {"insert"}


def test_bracketed_and_multipart_names():
    m = mod("CREATE PROC p AS UPDATE [db].[dbo].[item] SET [avg_cost] = 1 WHERE [id] = 2\nSELECT x FROM db..sale")
    assert m.writes["item"]["cols"] == {"avg_cost"}
    assert "sale" in m.reads


# ----- whole-database model: event-matched trigger cascade -----

def _db():
    return [
        mod("CREATE PROC sell AS INSERT INTO sale_line (sale_id, item_id, qty) VALUES (1, 2, 3)", "sell"),
        mod("CREATE TRIGGER t_line ON sale_line AFTER INSERT AS INSERT INTO stock_move (item_id, qty) SELECT item_id, qty FROM inserted", "t_line"),
        mod("CREATE TRIGGER t_move ON stock_move AFTER INSERT AS UPDATE item SET stock = stock + 1 FROM item JOIN inserted i ON i.item_id = item.id", "t_move"),
        # fires only on UPDATE(avg_cost); t_move writes stock -> must NOT continue the chain
        mod("CREATE TRIGGER t_cost ON item AFTER UPDATE AS IF UPDATE(avg_cost) INSERT audit (msg) VALUES ('c')", "t_cost"),
        # fires on DELETE only; nobody deletes item -> never reached
        mod("CREATE TRIGGER t_del ON item AFTER DELETE AS DELETE FROM stock_move WHERE item_id IN (SELECT id FROM deleted)", "t_del"),
        # listens to stock updates -> reached from t_move
        mod("CREATE TRIGGER t_stock ON item AFTER UPDATE AS IF UPDATE(stock) UPDATE shift SET closed = 0", "t_stock"),
    ]


def test_cascade_follows_written_operation_and_guarded_column():
    mdl = L.model(_db(), CAT)
    c = mdl["cascade"]
    assert c["sell"] == {"t_line"}
    assert c["t_line"] == {"t_move"}
    assert c["t_move"] == {"t_stock"}             # not t_cost (guard avg_cost) nor t_del (DELETE)
    assert "t_cost" not in c.get("t_move", set())
    assert mdl["cascade_depth"]["sell"] == 3
    assert mdl["cycles"] == []


def test_cycle_between_triggers_is_found():
    mods = [
        mod("CREATE TRIGGER a ON sale AFTER UPDATE AS UPDATE shift SET closed = 1", "a"),
        mod("CREATE TRIGGER b ON shift AFTER UPDATE AS UPDATE sale SET paid = 1", "b"),
        mod("CREATE TRIGGER r ON audit AFTER INSERT AS INSERT audit (msg) VALUES ('again')", "r"),
    ]
    mdl = L.model(mods, CAT)
    assert ["a", "b"] in mdl["cycles"]
    assert ["r"] in mdl["cycles"]  # direct recursion only matters with RECURSIVE_TRIGGERS on


def test_coverage_numbers_are_counts_not_claims():
    mods = _db()
    cov = L.coverage(mods, CAT, L.model(mods, CAT))
    assert cov["modules"] == 6 and cov["tables"] == 6
    assert cov["columns"] == sum(len(v) for v in CAT.columns.values())
    assert cov["columns_written_by_a_trigger"] >= 3
    assert cov["writing_modules_without_tran_or_try"] == 1   # 'sell'
    assert cov["cascade_depth_histogram"]


def test_validation_against_catalog_dependencies():
    mods = [mod("CREATE PROC p AS UPDATE item SET stock = 1 FROM item JOIN sale ON sale.id = item.id", "p")]
    v = L.validate(mods, [("p", "dbo.item"), ("p", "dbo.sale"), ("p", "dbo.shift")], CAT)
    assert (v["true_pos"], v["false_pos"], v["false_neg"]) == (2, 0, 1)
    assert v["recall"] == round(2 / 3, 4) and v["precision"] == 1.0


def test_public_output_has_no_names(tmp_path):
    mods = _db()
    out = L.public(mods, CAT, L.model(mods, CAT), {"sell": 1, "t_line": 2, "sale_line": 3, "sale_line.qty": 4})
    text = json.dumps(out)
    for name in ("sell", "t_line", "sale_line", "qty", "stock", "item"):
        assert f'"{name}' not in text, name
    assert [1, 4, "write"] in out["edges"] and [1, 2, "fires"] in out["edges"]


def test_cli_end_to_end(tmp_path):
    d = tmp_path / "mods"
    d.mkdir()
    (d / "dbo.sell.sql").write_text("CREATE PROC sell AS INSERT INTO sale_line (qty) VALUES (1)", encoding="utf-8")
    (d / "dbo.t_line.sql").write_bytes("CREATE TRIGGER t_line ON sale_line AFTER INSERT AS UPDATE item SET stock = 0".encode("utf-16"))
    cols = tmp_path / "cols.csv"
    cols.write_text("table,column\n" + "\n".join(f"{t},{c}" for t, cs in CAT.columns.items() for c in sorted(cs)), encoding="utf-8")
    deps = tmp_path / "deps.csv"
    deps.write_text("sell,dbo.sale_line\nt_line,dbo.item\n", encoding="utf-8")
    local = tmp_path / "lineage.local.json"
    r = subprocess.run([sys.executable, "-I", str(Path(L.__file__)), str(d), str(cols), "--out", str(local),
                        "--public", "--validate-deps", str(deps)], capture_output=True, text=True, check=True)
    pub = json.loads(r.stdout)
    assert pub["validation_vs_catalog"]["recall"] == 1.0
    assert pub["coverage"]["cascade_edges_event_matched"] == 1
    assert "sale_line" not in r.stdout
    full = json.loads(local.read_text(encoding="utf-8"))
    assert full["cascade"] == {"sell": ["t_line"]}


def test_validation_does_not_count_the_trigger_parent_reached_through_inserted():
    # sys.sql_expression_dependencies does not list the parent for "inserted"; the analyser maps
    # inserted -> parent, which must not turn into a false positive.
    mods = [mod("CREATE TRIGGER t ON sale_line AFTER INSERT AS UPDATE item SET stock = 0 FROM item JOIN inserted i ON i.item_id = item.id", "t")]
    v = L.validate(mods, [("t", "dbo.item")], CAT)
    assert (v["false_pos"], v["precision"], v["recall"]) == (0, 1.0, 1.0)


def test_trigger_header_with_execute_as_and_replication_clause():
    m = mod("""ALTER TRIGGER [dbo].[t] ON [dbo].[sale] WITH EXECUTE AS CALLER
    AFTER UPDATE, DELETE NOT FOR REPLICATION AS
    SET NOCOUNT ON
    UPDATE shift SET closed = 1 WHERE id IN (SELECT shift_id FROM deleted)""")
    assert (m.name, m.parent, m.events) == ("t", "sale", {"update", "delete"})
    assert m.writes["shift"]["cols"] == {"closed"}
    assert m.reads["sale"] == {"shift_id"}


def test_never_crashes_on_garbage():
    """466 real modules include odd text; one crash would hide a whole module. Seeded fuzz."""
    import random
    rnd = random.Random(4000)
    words = ["UPDATE", "SET", "FROM", "INSERT", "INTO", "(", ")", ",", "=", "[x", "]", "'", "/*", "*/", "--",
             "inserted", "WITH", "MERGE", "WHEN", "THEN", "EXEC", "@v", "#t", "item", "stock", ".", "..", "\n",
             "CREATE", "TRIGGER", "ON", "AS", "DELETE", "N'", "\"q", "SELECT", "BEGIN", "TRAN", "UPDATE("]
    mods = []
    for i in range(400):
        sql = " ".join(rnd.choice(words) for _ in range(rnd.randint(0, 60)))
        mods.append(L.analyse(sql, CAT, name=f"g{i}"))
    L.coverage(mods, CAT, L.model(mods, CAT))
