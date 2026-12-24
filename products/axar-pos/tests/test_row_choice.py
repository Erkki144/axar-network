"""F72: no answer may depend on which row the database happens to return first (F71 did)."""
import ast
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from test_inventory import GROSS_10_NET, inv, run_worker  # noqa: F401 - fixture
from test_recipe_preview_cost import home, into, warehouse

CODE = Path(__file__).parents[1] / "axar_pos"
# No choice to make there: (file, function) -> why.
ONE_ROW = {
    ("catalog.py", "_set_barcodes"): "asks only if a barcode is taken; the product is named in the refusal",
    ("drawer_sync.py", "_join"): "asks only if the drawer is already claimed",
    ("inventory.py", "_restocked_sale_line"): "one line number of one refund",
    ("offline.py", "queue"): "asks only if anything was refused",
    ("reconcile.py", "_held_unit"): "a product is once on a bill (unique), and a bill becomes one sale",
    ("services.py", "check_free_refund"): "one person by id",
}
FRESH = (ast.List, ast.Dict, ast.Set, ast.Call, ast.Constant, ast.ListComp, ast.DictComp)


def picks(source):
    """(function, line, what) for every place that takes one row of an unordered query as THE answer."""
    tree = ast.parse(source)
    up = {c: p for p in ast.walk(tree) for c in ast.iter_child_nodes(p)}

    def function(n):
        while n in up and not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            n = up[n]
        return getattr(n, "name", "<module>")

    def only_asks_if_any(n):
        while n in up:
            p = up[n]
            if isinstance(p, ast.Compare):
                return all(isinstance(c, ast.Constant) and c.value is None for c in p.comparators)
            if isinstance(p, ast.BoolOp) or isinstance(p, ast.UnaryOp) and isinstance(p.op, ast.Not):
                return True
            if isinstance(p, (ast.If, ast.IfExp, ast.While)):
                return p.test is n
            if isinstance(p, ast.stmt):
                return False
            n = p
        return False

    out = []
    for n in ast.walk(tree):
        if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)):
            continue
        whole = ast.unparse(n)
        if (n.func.attr == "first" and not n.args or n.func.attr == "limit" and ast.unparse(n.args[0]) == "1") \
                and "order_by" not in whole and not only_asks_if_any(n):
            out.append((function(n), n.lineno, n.func.attr))
        if n.func.attr == "setdefault" and len(n.args) == 2 and not isinstance(n.args[1], FRESH):
            loop = n
            while loop in up and not isinstance(loop, ast.For):
                loop = up[loop]
            if isinstance(loop, ast.For) and "select(" in ast.unparse(loop.iter) and "order_by" not in ast.unparse(loop.iter):
                out.append((function(n), n.lineno, "setdefault"))
    return out


def test_the_database_under_the_tests_returns_unordered_rows_reversed():
    with create_engine("sqlite://").connect() as c:
        c.execute(text("CREATE TABLE t (a)"))
        c.execute(text("INSERT INTO t VALUES (1), (2)"))
        assert list(c.scalars(text("SELECT a FROM t"))) == [2, 1]


def test_no_code_takes_whichever_row_comes_first():
    found = {(f.name, fn): (line, what) for f in sorted(CODE.glob("**/*.py")) for fn, line, what in picks(f.read_text())}
    assert {k: v for k, v in found.items() if k not in ONE_ROW} == {}, "add ORDER BY, or say in ONE_ROW why only one row can match"
    assert set(ONE_ROW) <= set(found), "remove what no longer applies from ONE_ROW"


@pytest.mark.parametrize("code,bad", [
    ("def f():\n for b in s.scalars(select(B)):\n  costs.setdefault(b.item, b.cost)", True),        # F71 as it was
    ("def f():\n for b in s.scalars(select(B).order_by(B.id)):\n  costs.setdefault(b.item, b.cost)", False),
    ("def f():\n for b in s.scalars(select(B)):\n  x.setdefault(b.item, []).append(b)", False),
    ("def f():\n return s.scalars(select(B)).first()", True),
    ("def f():\n return s.scalar(select(B.cost).limit(1))", True),
    ("def f():\n return s.scalar(select(B.cost).order_by(B.id).limit(1))", False),
    ("def f():\n return s.scalar(select(B.id).limit(1)) is not None", False),
    ("def f():\n if s.scalar(select(B.id).limit(1)):\n  pass", False),
    ("def f():\n return s.scalar(select(B.cost).limit(1)) == 5", True),
])
def test_the_check_itself_knows_a_choice_from_a_question(code, bad):
    assert bool(picks(code)) is bad


@pytest.mark.parametrize("sells_from", ["first", "second"])
def test_the_preview_promises_what_the_sale_then_costs(a, inv, sells_from):  # noqa: F811
    """Two answers to one question must agree: the preview against the cost the books take for the next sale."""
    cold = warehouse(inv, "KYLM", home(inv))
    into(inv, inv["wh"], "A", 5)
    into(inv, cold, "B", 9)
    if sells_from == "second":
        assert inv["m"].put(f"/api/v1/inventory/warehouses/{cold}", {"is_default": True}).status_code == 200
    lines = [{"item_id": inv["potato"], "qty_micro": 200_000}]
    shown = inv["m"].post("/api/v1/inventory/recipes/preview", {"product_id": inv["supp"], "lines": lines}).json()
    assert inv["m"].post("/api/v1/inventory/recipes", {"product_id": inv["supp"], "valid_from": "2026-01-01",
                                                       "lines": lines}).status_code == 201
    a.open_drawer()
    assert a.sell([("SUPP", 1)], GROSS_10_NET).status_code == 201
    run_worker(inv)
    booked = inv["m"].get("/api/v1/inventory/margin?business_date=2026-03-10").json()
    assert (shown["cost_per_unit_cents"], shown["margin_cents"]) == (booked["cogs_cents"], booked["gross_margin_cents"])
