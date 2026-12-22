"""#48 slice 1: what happens to returned goods, per refund line.

restock  sealed resale goods (stock mode "item") go back into the warehouse
         they left, at the cost they left with; that cost leaves COGS again
waste    written off with a reason (the goods already left stock at the sale)
none     no physical movement (default; what every refund did before #48)

Prepared food (recipe) is NEVER put back as raw ingredients. The server
decides; the till only asks. Runs on SQLite and PostgreSQL (AXAR_TEST_PG).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from axar_pos import worker
from axar_pos.models import Product
from test_inventory import KG, deliver, recipe

BOTTLE_NET = 100            # € 1.00 net per bottle (24 for € 24.00)
COLA_PRICE = 250
SUPP_PRICE = 1240


@pytest.fixture
def shop(a, app, settings):
    m = a.as_role("manager")
    with app.state.session_factory() as s:
        s.add_all([Product(tenant_id="t-a", sku="COLA", name="Cola 0,5 l", price_cents=COLA_PRICE),
                   Product(tenant_id="t-a", sku="SUPP", name="Kartulisupp", price_cents=SUPP_PRICE)])
        s.commit()
    loc = next(r for r in a.get("/api/v1/registers").json() if r["code"] == "R1")["location"]["id"]
    wh = m.post("/api/v1/inventory/warehouses", {"location_id": loc, "code": "W1", "name": "Ladu", "is_default": True})
    pot = m.post("/api/v1/inventory/items", {"sku": "POTATO", "name": "Kartul", "kind": "ingredient", "uom": "kg"})
    bot = m.post("/api/v1/inventory/items", {"sku": "BOTTLE", "name": "Cola pudel", "kind": "resale", "uom": "pcs"})
    sup = m.post("/api/v1/inventory/suppliers", {"code": "FARM", "name": "Talu OÜ"})
    inv = {"m": m, "wh": wh.json()["id"], "potato": pot.json()["id"], "sup": sup.json()["id"],
           "supp": a.product_id("SUPP"), "settings": settings, "app": app}
    deliver(inv, extra_lines=[{"item_id": bot.json()["id"], "qty_micro": 24 * KG, "net_cents": 24 * BOTTLE_NET,
                               "vat_rate_bp": 2400}])                      # 10 kg potato € 50, 24 bottles € 24
    recipe(inv, per_portion=200_000)
    assert m.post("/api/v1/inventory/sell-item", {"product_id": a.product_id("COLA"),
                                                  "item_id": bot.json()["id"]}).status_code == 200
    a.open_drawer(10_000)
    sale = a.sell([("COLA", 3), ("SUPP", 2), ("KOHV", 1)], 5_000)
    assert sale.status_code == 201, sale.text
    run(app, settings)
    return {"a": a, "m": m, "app": app, "settings": settings, "sale": sale.json(), "bottle": bot.json()["id"],
            "potato": pot.json()["id"]}


def run(app, settings):
    worker.run_once(app.state.request_factory, settings, "t")


def stock(shop, item):
    return next(x for x in shop["m"].get("/api/v1/inventory/stock").json() if x["item_id"] == item)


def cogs(shop):
    return shop["m"].get("/api/v1/inventory/margin?business_date=2026-03-10").json()["cogs_cents"]


def refund(shop, lines, key=None):
    """lines: (sale line_no, qty, disposition, reason)"""
    body = {"register_id": shop["a"].register_id(), "reason": "klient tagastas",
            "lines": [{"line_no": n, "quantity": q, "disposition": d, **({"waste_reason": w} if w else {})}
                      for n, q, d, w in lines]}
    return shop["m"].post(f"/api/v1/sales/{shop['sale']['id']}/refunds", body,
                          headers={"Idempotency-Key": key or str(uuid.uuid4())})


def recon(shop):
    rep = shop["m"].get("/api/v1/admin/reconciliation").json()
    return rep, {c["check"]: c for c in rep["checks"]}


def test_sealed_goods_go_back_at_their_cost_and_prepared_food_is_written_off(shop):
    assert stock(shop, shop["bottle"])["qty_micro"] == 21 * KG
    assert stock(shop, shop["potato"])["qty_micro"] == 9_600_000
    cogs_before = cogs(shop)                                   # 3 bottles € 3.00 + 0.4 kg potato € 2.00
    assert cogs_before == 3 * BOTTLE_NET + 200
    r = refund(shop, [(1, 2, "restock", None), (2, 1, "waste", "kukkus maha"), (3, 1, "none", None)])
    assert r.status_code == 201, r.text
    assert [(x["disposition"], x["waste_reason"]) for x in r.json()["lines"]] == [
        ("restock", None), ("waste", "kukkus maha"), ("none", None)]
    assert stock(shop, shop["bottle"])["qty_micro"] == 21 * KG              # nothing moves before the worker
    run(shop["app"], shop["settings"])
    b = stock(shop, shop["bottle"])
    assert (b["qty_micro"], b["value_cents"]) == (23 * KG, 23 * BOTTLE_NET)  # 2 back, at € 1.00 each
    assert stock(shop, shop["potato"])["qty_micro"] == 9_600_000           # soup is never restocked
    assert cogs(shop) == cogs_before - 2 * BOTTLE_NET                       # restocked cost leaves COGS
    run(shop["app"], shop["settings"])                                      # redelivery: nothing twice
    assert stock(shop, shop["bottle"])["qty_micro"] == 23 * KG
    rep, by = recon(shop)
    assert rep["ok"] and by["R9.stock_consumption"]["status"] == "ok" and by["R10.stock_ledger"]["status"] == "ok"

    r = refund(shop, [(1, 1, "restock", None)])                            # the last bottle of the line
    assert r.status_code == 201
    run(shop["app"], shop["settings"])
    assert stock(shop, shop["bottle"])["qty_micro"] == 24 * KG
    assert refund(shop, [(1, 1, "restock", None)]).json()["error"] == "over_refund"


@pytest.mark.parametrize("line, msg", [
    ((2, 1, "restock", None), "prepared food"),                 # recipe: never back as ingredients
    ((2, 1, "waste", None), "needs a reason"),
    ((3, 1, "restock", None), "sealed stocked goods"),          # coffee is not stock-tracked
    ((3, 1, "waste", "külm"), "not stock-tracked"),
])
def test_the_server_refuses_dispositions_that_would_falsify_stock(shop, line, msg):
    r = refund(shop, [line])
    assert r.status_code == 422 and r.json()["error"] == "invalid_refund" and msg in r.json()["message"], r.text
    run(shop["app"], shop["settings"])
    assert stock(shop, shop["bottle"])["qty_micro"] == 21 * KG             # nothing recorded


def test_disposition_is_part_of_the_idempotent_request(shop):
    key = str(uuid.uuid4())
    assert refund(shop, [(1, 1, "restock", None)], key=key).status_code == 201
    assert refund(shop, [(1, 1, "restock", None)], key=key).status_code == 200      # replay
    r = refund(shop, [(1, 1, "waste", "katki")], key=key)                         # same key, other disposition
    assert r.status_code == 409
    run(shop["app"], shop["settings"])
    assert stock(shop, shop["bottle"])["qty_micro"] == 22 * KG


@pytest.mark.parametrize("sql, reason", [
    ("DELETE FROM stock_movements WHERE kind = 'refund_restock'", "exactly one stock movement"),
    ("UPDATE refund_lines SET disposition = 'none' WHERE disposition = 'restock'", "not marked restock"),
])
def test_reconciliation_names_a_missing_or_unasked_restock(shop, sql, reason):
    assert refund(shop, [(1, 2, "restock", None)]).status_code == 201
    run(shop["app"], shop["settings"])
    with shop["app"].state.admin_engine.begin() as c:
        c.execute(text(sql))
    rep, by = recon(shop)
    assert not rep["ok"] and any(reason in p["reason"] for p in by["R9.stock_consumption"]["problems"]), by


def test_a_historical_recipe_does_not_become_a_restockable_item(shop):
    m = shop["m"]
    pid = shop["a"].product_id("SUPP")
    card = m.get(f"/api/v1/catalog/products/{pid}").json()
    assert m.put(f"/api/v1/catalog/products/{pid}",
                 {"version":card["version"], "stock_mode":"none"}).status_code == 200
    assert m.post("/api/v1/inventory/sell-item",
                  {"product_id":pid, "item_id":shop["bottle"]}).status_code == 200
    detail = m.get(f"/api/v1/sales/{shop['sale']['id']}").json()
    assert [ln["refund_stock_mode"] for ln in detail["lines"]] == ["item", "recipe", "none"]
    rejected = refund(shop, [(2, 1, "restock", None)])
    assert rejected.status_code == 422 and "prepared food" in rejected.text
    r = refund(shop, [(2, 1, "waste", "toit riknenud")])
    assert r.status_code == 201
    run(shop["app"], shop["settings"])
    assert stock(shop, shop["bottle"])["qty_micro"] == 21 * KG
    assert stock(shop, shop["potato"])["qty_micro"] == 9_600_000


def test_unproven_original_stock_plan_does_not_authorize_restock(shop):
    with shop["app"].state.admin_engine.begin() as s:
        s.execute(text("UPDATE sales SET consumption_planned=false WHERE id=:id"), {"id":shop["sale"]["id"]})
    detail = shop["m"].get(f"/api/v1/sales/{shop['sale']['id']}").json()
    assert all(ln["refund_stock_mode"] is None for ln in detail["lines"])
    rejected = refund(shop, [(1, 1, "restock", None)])
    assert rejected.status_code == 422 and "unresolved" in rejected.text
    r = refund(shop, [(1, 1, "none", None)])
    assert r.status_code == 201
    run(shop["app"], shop["settings"])
    assert stock(shop, shop["bottle"])["qty_micro"] == 21 * KG


def test_stock_consumer_holds_refund_if_actual_outgoing_movement_is_missing(shop):
    accepted = refund(shop, [(1, 1, "restock", None)])
    assert accepted.status_code == 201
    refund_id = accepted.json()["id"]
    # Synthetic corruption before the stock consumer sees this refund. The
    # frozen sale plan still exists; do not infer an outgoing cost of zero.
    with shop["app"].state.admin_engine.begin() as s:
        s.execute(text("DELETE FROM stock_movements WHERE tenant_id='t-a' AND ref_id=:sale "
                       "AND kind='sale_consumption' AND ref_line=100"), {"sale":shop["sale"]["id"]})
    outcomes = worker.run_once(shop["app"].state.request_factory, shop["settings"], "test-restock-guard")
    result = outcomes[("stock.consume","t-a")]
    assert result.failed or result.blocked
    with shop["app"].state.admin_engine.connect() as c:
        assert c.scalar(text("SELECT count(*) FROM stock_movements WHERE tenant_id='t-a' AND ref_id=:ref "
                             "AND kind='refund_restock'"), {"ref":refund_id}) == 0
    assert stock(shop, shop["bottle"])["qty_micro"] == 21 * KG
