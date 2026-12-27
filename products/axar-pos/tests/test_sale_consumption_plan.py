"""#69 part 2 / V03 (AXAR PRIME, AION): WHAT a sale takes from stock is decided when the sale is made.

The stock consumer runs after the sale commits (outbox worker). It used to resolve the product's
stock mode, variant source and RECIPE VERSION at consumer time: a recipe changed from 250 g to
400 g between the sale and a delayed worker run took 400 g for a sale made with 250 g. Expected
now: the sale transaction stores an append-only consumption plan (item, quantity, warehouse,
recipe id + version); the consumer applies exactly that, once; R9 compares movements with the
plan exactly. A sale whose consumption cannot be resolved at sale time (no recipe yet) is NOT
blocked: it stays unplanned and keeps the old behaviour. Runs on SQLite and PostgreSQL."""

from __future__ import annotations

import pytest
from sqlalchemy import select, text, update

from axar_pos import events
from axar_pos.models import AppendOnlyViolation, Product, Sale, SaleConsumptionPlan, StockMovement
from test_inventory import GROSS_10_NET, KG, deliver, inv, recipe, run_worker  # noqa: F401  (fixture)
from test_payments import bill, open_bill, pay

G250, G400 = 250_000, 400_000


def plan_of(inv, sale_id):
    with inv["app"].state.session_factory() as s:
        sale = s.get(Sale, sale_id)
        rows = s.scalars(select(SaleConsumptionPlan).where(SaleConsumptionPlan.sale_id == sale_id)
                         .order_by(SaleConsumptionPlan.ref_line)).all()
        return sale.consumption_planned, [(r.ref_line, r.item_id, r.qty_micro, r.recipe_version) for r in rows]


def taken(inv, sale_id):
    with inv["app"].state.session_factory() as s:
        return sorted((m.ref_line, m.qty_micro) for m in s.scalars(select(StockMovement).where(
            StockMovement.kind == "sale_consumption", StockMovement.ref_id == sale_id)))


def potato(inv):
    return sum(x["qty_micro"] for x in inv["m"].get("/api/v1/inventory/stock").json() if x["item_id"] == inv["potato"])


def r9(inv):
    r = inv["m"].get("/api/v1/admin/reconciliation")
    assert r.status_code == 200, r.text
    rep = r.json()
    return rep, next(c for c in rep["checks"] if c["check"] == "R9.stock_consumption")


def test_recipe_changed_before_the_worker_keeps_the_recipe_of_the_sale(a, inv):
    """V03: 2 portions sold with 250 g; the recipe becomes 400 g before the worker runs.
    Expected 500 g out (not 800 g); a sale after the change takes 400 g; reruns change nothing."""
    deliver(inv)
    recipe(inv, G250)
    a.open_drawer()
    first = a.sell([("SUPP", 2)], 2 * GROSS_10_NET).json()["id"]
    assert plan_of(inv, first) == (True, [(101, inv["potato"], 2 * G250, 1)])
    recipe(inv, G400)                                       # version 2, same valid_from: wins from now on
    second = a.sell([("SUPP", 1)], GROSS_10_NET).json()["id"]
    assert plan_of(inv, second) == (True, [(101, inv["potato"], G400, 2)])
    for _ in range(3):                                      # idempotent
        run_worker(inv)
    assert taken(inv, first) == [(101, -2 * G250)] and taken(inv, second) == [(101, -G400)]
    assert potato(inv) == 10 * KG - 2 * G250 - G400
    rep, c = r9(inv)
    assert rep["ok"] and c["status"] == "ok", c


def test_bill_paid_by_card_keeps_the_recipe_of_the_sale(a, inv):
    deliver(inv)
    recipe(inv, G250)
    a.open_drawer()
    o = open_bill(a, [("SUPP", 3)])
    total = bill(a, o["id"])["total_cents"]
    r = pay(a, o["id"], "card", total, total, simulate="approved")
    assert r.status_code == 201, r.text
    sale_id = r.json()["bill"]["sale_id"]
    assert plan_of(inv, sale_id) == (True, [(101, inv["potato"], 3 * G250, 1)])
    recipe(inv, G400)
    run_worker(inv)
    assert taken(inv, sale_id) == [(101, -3 * G250)]
    assert r9(inv)[0]["ok"]


def test_offer_unstocked_after_the_sale_still_takes_what_the_sale_planned(a, inv):
    """The manager turns stock tracking off before the worker ran: the sale was made stocked."""
    deliver(inv)
    recipe(inv, G250)
    a.open_drawer()
    sale_id = a.sell([("SUPP", 1)], GROSS_10_NET).json()["id"]
    with inv["app"].state.session_factory() as s:          # setup change (no API turns a recipe off yet)
        s.execute(update(Product).where(Product.id == inv["supp"]).values(stock_mode="none"))
        s.commit()
    run_worker(inv)
    assert taken(inv, sale_id) == [(101, -G250)]
    assert r9(inv)[0]["ok"]


def test_unstocked_sale_plans_nothing_and_later_stocking_is_not_doubted(a, inv):
    """Sold before the offer had a recipe: planned, with nothing to take. Stocking it later does
    not make R9 wait on that sale (before: "no stock movement although stocked now")."""
    deliver(inv)
    a.open_drawer()
    sale_id = a.sell([("SUPP2", 1)], GROSS_10_NET).json()["id"]
    assert plan_of(inv, sale_id) == (True, [])
    run_worker(inv)
    recipe(inv, G250, product="supp2")
    rep, c = r9(inv)
    assert rep["ok"] and c["pending"] == [] and taken(inv, sale_id) == []


def test_unresolvable_at_sale_time_is_not_blocked_and_resolves_later(a, inv):
    """Recipe mode without a recipe valid on the business date: the sale goes through unplanned;
    the consumer waits visibly; once the recipe exists the retry consumes it (old behaviour)."""
    deliver(inv)
    recipe(inv, G250)
    with inv["app"].state.session_factory() as s:          # recipe valid only from the future
        s.execute(text("UPDATE recipes SET valid_from = '2099-01-01'"))
        s.commit()
    a.open_drawer()
    r = a.sell([("SUPP", 1)], GROSS_10_NET)
    assert r.status_code == 201, r.text
    sale_id = r.json()["id"]
    assert plan_of(inv, sale_id) == (False, [])
    run_worker(inv)
    assert taken(inv, sale_id) == []
    with inv["app"].state.session_factory() as s:
        s.execute(text("UPDATE recipes SET valid_from = '2026-01-01'"))
        s.commit()
    inv["settings"].clock.at += events.BACKOFF_MAX
    run_worker(inv)
    assert taken(inv, sale_id) == [(101, -G250)]
    assert r9(inv)[0]["ok"]


def test_plan_rows_are_append_only(a, inv):
    deliver(inv)
    recipe(inv, G250)
    a.open_drawer()
    sale_id = a.sell([("SUPP", 1)], GROSS_10_NET).json()["id"]
    with inv["app"].state.session_factory() as s:
        row = s.scalar(select(SaleConsumptionPlan).where(SaleConsumptionPlan.sale_id == sale_id))
        row.qty_micro = 1
        with pytest.raises(AppendOnlyViolation):
            s.flush()


@pytest.mark.parametrize("sql", [
    "UPDATE sale_consumption_plans SET qty_micro = qty_micro + 1",                 # plan says more
    "UPDATE stock_movements SET ref_line = 102 WHERE kind = 'sale_consumption'",    # moved line differs
])
def test_r9_fails_when_movements_differ_from_the_plan(a, inv, sql):
    deliver(inv)
    recipe(inv, G250)
    a.open_drawer()
    a.sell([("SUPP", 1)], GROSS_10_NET)
    run_worker(inv)
    assert r9(inv)[0]["ok"]
    with inv["app"].state.session_factory() as s:          # synthetic tamper of append-only rows
        s.execute(text(sql))
        s.commit()
    rep, c = r9(inv)
    assert not rep["ok"] and c["status"] == "fail" and c["problems"][0]["reason"].startswith("stock movements differ")


def test_plan_warehouse_must_match_the_sale(a, inv):
    """Tamper: the plan names another warehouse than the sale. Expected: consumer blocks, nothing moves."""
    deliver(inv)
    recipe(inv, G250)
    loc = next(w for w in inv["m"].get("/api/v1/inventory/warehouses").json() if w["id"] == inv["wh"])["location_id"]
    cold = inv["m"].post("/api/v1/inventory/warehouses", {"location_id": loc, "code": "K", "name": "Külm"}).json()["id"]
    a.open_drawer()
    sale_id = a.sell([("SUPP", 1)], GROSS_10_NET).json()["id"]
    with inv["app"].state.session_factory() as s:
        s.execute(text("UPDATE sale_consumption_plans SET warehouse_id = :w"), {"w": cold})
        s.commit()
    for _ in range(events.MAX_ATTEMPTS + 1):
        run_worker(inv)
        inv["settings"].clock.at += events.BACKOFF_MAX
    assert taken(inv, sale_id) == [] and potato(inv) == 10 * KG


def test_open_bill_takes_the_recipe_valid_when_the_bill_is_paid(a, inv):
    """Boundary pinned on purpose (AION 18.12: order vs kitchen vs payment). The bill is opened
    with a 250 g recipe, the recipe becomes 400 g, then the bill is paid: the plan is made at
    PAYMENT (the sale), so 400 g is taken. Whether stock should instead follow the moment the
    order went to the kitchen is an open owner decision (#69); this test makes any change to the
    boundary visible instead of silent."""
    deliver(inv)
    recipe(inv, G250)
    a.open_drawer()
    o = open_bill(a, [("SUPP", 1)])
    recipe(inv, G400)
    total = bill(a, o["id"])["total_cents"]
    sale_id = pay(a, o["id"], "card", total, total, simulate="approved").json()["bill"]["sale_id"]
    assert plan_of(inv, sale_id) == (True, [(101, inv["potato"], G400, 2)])
    run_worker(inv)
    assert taken(inv, sale_id) == [(101, -G400)]
