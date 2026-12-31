"""F73: a till's database made by an older release becomes exactly what a new one is, or the start is refused."""
import hashlib
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from axar_pos import db, local_key
from axar_pos.models import SalesWarehouseSetting

OLDEST = Path(__file__).parent / "data" / "sqlite_schema_0042.sql"


def shape(engine):
    """Every table with its columns (type, may be empty), indexes, unique and check rules, and links."""
    i = inspect(engine)
    return {t: {"columns": {c["name"]: (str(c["type"]), c["nullable"]) for c in i.get_columns(t)},
                "indexes": {(x["name"], bool(x["unique"]), tuple(x["column_names"])) for x in i.get_indexes(t)},
                "uniques": {tuple(u["column_names"]) for u in i.get_unique_constraints(t)},
                "checks": {c["sqltext"] for c in i.get_check_constraints(t)},
                "links": {(tuple(f["constrained_columns"]), f["referred_table"]) for f in i.get_foreign_keys(t)}} for t in i.get_table_names()}


def database(path, change=""):
    c = sqlite3.connect(path)
    c.executescript(OLDEST.read_text() + change)
    c.execute("INSERT INTO tenants (id, name) VALUES ('t-a', 'Vana kohvik')")
    c.commit()
    c.close()
    return db.make_engine(f"sqlite:///{path}")


def test_the_oldest_supported_database_becomes_exactly_a_new_one(tmp_path):
    """A new column, index or rule without its upgrade step fails HERE: add the step to ``db.migrate``."""
    new = db.make_engine(f"sqlite:///{tmp_path / 'new.db'}")
    db.migrate(new)
    old = database(tmp_path / "old.db")
    assert shape(old) != shape(new)                 # there is something to upgrade
    db.migrate(old)
    want, got = shape(new), shape(old)
    assert {t: got.get(t) for t in want if got.get(t) != want[t]} == {}
    db.migrate(old)                                 # every start runs it again
    assert shape(old) == want
    for e in (new, old):                            # what the rule is about, not only its name
        with e.connect() as c:
            assert "part_of IS NULL" in c.exec_driver_sql(
                "SELECT sql FROM sqlite_master WHERE name = 'uq_one_open_order_per_table'").scalar_one()
    with old.connect() as c:
        assert c.exec_driver_sql("SELECT name FROM tenants").scalar_one() == "Vana kohvik"


def test_an_encrypted_database_upgrades_exactly_like_a_plain_one(tmp_path):
    """F204: an encrypted till gets the next release too; what it is made of and holds is the same."""
    key = b"k" * 32
    database(tmp_path / "old.db").dispose()
    assert local_key.encrypt(tmp_path / "old.db", key) is True
    old, new = db.make_engine(f"sqlite:///{tmp_path / 'old.db'}", local_key=key), db.make_engine(f"sqlite:///{tmp_path / 'new.db'}")
    for e in (old, new, old):
        db.migrate(e)
    assert shape(old) == shape(new)
    with old.connect() as c:
        assert c.exec_driver_sql("SELECT name FROM tenants").scalar_one() == "Vana kohvik"
    assert "Vana kohvik".encode() not in (tmp_path / "old.db").read_bytes()


def test_a_database_it_cannot_upgrade_is_refused_and_left_as_it_was(tmp_path):
    path = tmp_path / "older.db"
    engine = database(path, "ALTER TABLE refunds DROP COLUMN card_refund_cents;")
    before = shape(engine)
    engine.dispose()
    was = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(RuntimeError, match=r"ära kustuta faili.*refunds\.card_refund_cents"):
        db.init_db(engine)
    assert shape(engine) == before
    engine.dispose()
    assert hashlib.sha256(path.read_bytes()).hexdigest() == was


def test_the_upgrade_keeps_what_stands_now_and_claims_nothing_earlier(tmp_path):
    """F107: the stock histories begin with the upgrade; a second start adds nothing."""
    old = database(tmp_path / "old.db")
    with old.begin() as c:
        c.exec_driver_sql("INSERT INTO locations (id, tenant_id, code, name) VALUES (1, 't-a', 'L', 'L')")
        c.exec_driver_sql("INSERT INTO warehouses (id, tenant_id, location_id, code, name, is_default) "
                          "VALUES (1, 't-a', 1, 'A', 'A', 1), (2, 't-a', 1, 'B', 'B', 0)")
    before = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.migrate(old)
    db.migrate(old)
    with Session(old) as s:
        [row] = s.scalars(select(SalesWarehouseSetting))
        assert (row.location_id, row.warehouse_id) == (1, 1) and row.since >= before


SHARES_0044 = """CREATE TABLE late_cost_shares (id INTEGER NOT NULL, tenant_id VARCHAR(64) NOT NULL, document_id VARCHAR(36) NOT NULL,
  refund_id VARCHAR(36) NOT NULL, sale_id VARCHAR(36) NOT NULL, sale_ref_line INTEGER NOT NULL, item_id INTEGER NOT NULL,
  warehouse_id INTEGER NOT NULL, qty_micro BIGINT NOT NULL, others_micro BIGINT NOT NULL, amount_cents BIGINT NOT NULL,
  created_at DATETIME NOT NULL, PRIMARY KEY (id),
  CONSTRAINT uq_late_cost_share UNIQUE (tenant_id, document_id, refund_id, sale_id, sale_ref_line));
  CREATE INDEX ix_late_cost_shares_sale_id ON late_cost_shares (sale_id);
  INSERT INTO locations (id, tenant_id, code, name) VALUES (1, 't-a', 'L', 'L');
  INSERT INTO warehouses (id, tenant_id, location_id, code, name, is_default) VALUES (1, 't-a', 1, 'A', 'A', 1);
  INSERT INTO items (id, tenant_id, sku, name, kind, uom, active) VALUES (1, 't-a', 'K', 'Kartul', 'ingredient', 'kg', 1);
  INSERT INTO suppliers (id, tenant_id, code, name) VALUES (1, 't-a', 'T', 'T');
  INSERT INTO supplier_documents (id, tenant_id, supplier_id, doc_type, doc_no, doc_date, warehouse_id, status, freight_cents, created_by, created_at)
    VALUES ('D', 't-a', 1, 'invoice', '1', '2026-03-10', 1, 'posted', 0, 'x', '2026-03-10 10:00:00.000000');
  INSERT INTO late_cost_shares VALUES (7, 't-a', 'D', '', 'S', 100, 1, 1, 4000000, 1, 400, '2026-03-10 10:00:00.000000'),
                                      (9, 't-a', 'D', 'R', 'S', 100, 1, 1, -1000000, 0, -100, '2026-03-11 10:00:00.000000');"""


def test_the_shares_of_late_invoices_move_whole_and_may_then_have_parts(tmp_path):
    """F146: SQLite cannot change the old rule, so the table is made again with every row in it."""
    old = database(tmp_path / "old.db", SHARES_0044)
    cols = "id, tenant_id, document_id, refund_id, sale_id, sale_ref_line, item_id, warehouse_id, qty_micro, others_micro, amount_cents, created_at"
    with old.connect() as c:
        before = c.exec_driver_sql(f"SELECT {cols} FROM late_cost_shares ORDER BY id").all()
    db.migrate(old)
    db.migrate(old)
    with old.connect() as c:
        assert c.exec_driver_sql(f"SELECT {cols} FROM late_cost_shares ORDER BY id").all() == before and len(before) == 2
        assert c.exec_driver_sql("SELECT DISTINCT part FROM late_cost_shares").all() == [(0,)]
    new = db.make_engine(f"sqlite:///{tmp_path / 'new.db'}")
    db.migrate(new)
    assert shape(old)["late_cost_shares"] == shape(new)["late_cost_shares"]
    assert not [t for t in shape(old) if "before" in t]


def test_a_migration_never_makes_a_clock_without_a_zone():
    """PostgreSQL keeps times with a zone. SQLite cannot tell the difference, so a missing one was seen only in CI."""
    from pathlib import Path

    import axar_pos

    steps = sorted((Path(axar_pos.__file__).parent / "migrations" / "versions").glob("0*.py"))
    assert len(steps) > 50
    assert [f.name for f in steps if "sa.DateTime()" in (t := f.read_text("utf-8")) or "sa.DateTime," in t or "sa.TIMESTAMP()" in t] == []


def test_the_log_is_kept_row_by_row_when_its_table_is_made_again(tmp_path):
    """F147: every row, its number and its text stay, and the next row takes the next number."""
    old = database(tmp_path / "old.db", """
        INSERT INTO auth_events (id, tenant_id, at, event, outcome, detail) VALUES
          (3, NULL, '2026-03-10 10:00:00.000000', 'login', 'fail', NULL),
          (8, NULL, '2026-03-10 10:00:01.000000', 'login', 'ok', '{"a": "õ"}');""")
    q = "SELECT id, tenant_id, at, event, outcome, staff_id, device_id, session_id, ip, detail FROM auth_events ORDER BY id"
    with old.connect() as c:
        before = c.exec_driver_sql(q).all()
    db.migrate(old)
    db.migrate(old)
    with old.begin() as c:
        assert c.exec_driver_sql(q).all() == before and len(before) == 2
        c.exec_driver_sql("INSERT INTO auth_events (at, event, outcome, detail) VALUES ('2026-03-11 10:00:00.000000', 'x', 'ok', ?)", ("x" * 5000,))
        assert c.exec_driver_sql("SELECT id, length(detail) FROM auth_events ORDER BY id DESC LIMIT 1").one() == (9, 5000)


def test_a_till_of_last_week_gets_the_new_columns_too(tmp_path):
    """The oldest database has some tables made again whole; one that already passed that needs each step itself."""
    new = db.make_engine(f"sqlite:///{tmp_path / 'week.db'}")
    db.migrate(new)
    want = shape(new)
    with new.begin() as c:
        c.exec_driver_sql("DROP INDEX uq_one_open_order_per_table")
        c.exec_driver_sql("CREATE UNIQUE INDEX uq_one_open_order_per_table ON orders (table_id) WHERE status IN ('open', 'partially_paid')")
        for table, col in (("order_lines", "extras"), ("kitchen_ticket_lines", "extras"), ("kitchen_ticket_lines", "crossed_at"), ("sale_lines", "extra_of"),
                           ("orders", "away"), ("orders", "guests"), ("sales", "away"), ("kitchen_tickets", "away"), ("product_groups", "course"),
                           ("products", "discount_max_pct"), ("product_groups", "discount_max_pct"),
                           ("order_lines", "discount_name"), ("sale_lines", "discount_name"),
                           ("order_lines", "combo_no"), ("order_lines", "combo_version_id"), ("order_lines", "combo_name"),
                           ("order_lines", "combo_off_cents"), ("sale_lines", "combo_no"), ("sale_lines", "combo_version_id"),
                           ("sale_lines", "combo_name"), ("sale_lines", "combo_off_cents"), ("kitchen_ticket_lines", "combo_name")):
            c.exec_driver_sql(f"ALTER TABLE {table} DROP COLUMN {col}")
    assert shape(new) != want
    db.migrate(new)
    assert {t: v for t, v in shape(new).items() if v != want[t]} == {}


def test_a_guests_bill_from_before_the_upgrade_belongs_to_its_table(tmp_path):
    """0118: a till that already has guests' bills learns whose company each was; the bill it was split from is known."""
    new = db.make_engine(f"sqlite:///{tmp_path / 'yesterday.db'}")
    db.migrate(new)
    want = shape(new)
    with new.begin() as c:                          # SQLite cannot drop a column that points at its own table
        c.exec_driver_sql("DROP INDEX ix_orders_visit_of")
        c.exec_driver_sql("DROP INDEX ix_orders_merged_into")
        made = c.exec_driver_sql("SELECT sql FROM sqlite_master WHERE name = 'orders'").scalar_one()
        before = "\n".join(ln for ln in made.splitlines() if "visit_of" not in ln)
        before = re.sub(r",\s*\)$", "\n)", before.rstrip())
        assert before != made
        rest = [r[0] for r in c.exec_driver_sql("SELECT sql FROM sqlite_master WHERE tbl_name = 'orders' AND type = 'index' AND sql IS NOT NULL")]
        c.exec_driver_sql("DROP TABLE orders")
        c.exec_driver_sql(before)
        for one in rest:
            c.exec_driver_sql(one)
        c.exec_driver_sql("INSERT INTO tenants (id, name) VALUES ('t', 'Kohvik')")
        c.exec_driver_sql("INSERT INTO locations (id, tenant_id, code, name) VALUES (1, 't', 'L1', 'Saal')")
        c.exec_driver_sql("INSERT INTO dining_tables (id, tenant_id, location_id, code, name, active) VALUES (1, 't', 1, 'A1', 'Laud 1', 1)")
        for one, of in (("table", None), ("guest", "table")):
            c.exec_driver_sql("INSERT INTO orders (id, tenant_id, location_id, table_id, status, version, opened_by, created_at, updated_at, part_of) "
                              "VALUES (?, 't', 1, 1, 'open', 1, 'anna', '2026-03-10 10:00:00.000000', '2026-03-10 10:00:00.000000', ?)", (one, of))
    assert shape(new) != want
    db.migrate(new)
    db.migrate(new)
    assert shape(new)["orders"] == want["orders"]
    with new.connect() as c:
        assert c.exec_driver_sql("SELECT id, visit_of FROM orders ORDER BY id").all() == [("guest", "table"), ("table", None)]
