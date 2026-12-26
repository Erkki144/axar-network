"""F107 (PRIME 26.12): a till's sale that reaches the centre after the office changed what the product takes
from stock. The goods left the shelf when the sale was made, so what was linked THEN is taken.

An enrolled till with real identity and the centre. A: 10 pcs for 10 €, B: 10 pcs for 30 €; two sold from A.
Right: A 8 pcs / 8 €, B 10 pcs / 30 €, cost 2 €. Before: A 10 / 10 €, B 8 / 24 €, cost 6 €."""

from datetime import timedelta

import pytest
from test_auth import open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_drawer_sync import deliver as contact
from test_edge_setup import central, make_till, till  # noqa: F401 - fixtures
from test_inventory import KG, deliver, stock_of
from test_offline_refund_stock import setup_stock
from test_till_bills import by_card, failed_checks, kati, reg  # noqa: F401 - fixtures
from test_till_refund_stock import pid, work

from axar_pos.models import ProductStockSetting, SaleConsumptionPlan


def ok(r, code=200):
    assert r.status_code == code, r.text
    return r.json()


def link(shop, item_id):
    ok(shop["w"].admin().post("/api/v1/inventory/sell-item", {"product_id": pid(shop), "item_id": item_id}))


@pytest.fixture
def goods(shop, till, kati):
    inv, _ = setup_stock(shop["adm"], shop["loc"], pid(shop))                 # A = PACK, 10 pcs for 10 €
    b = ok(shop["adm"].post("/api/v1/inventory/items",
                            {"sku": "PACK-B", "name": "Teine pakk", "kind": "resale", "uom": "pcs"}), 201)["id"]
    deliver({**inv, "potato": b}, doc_no="B", qty=10 * KG, net=3000)
    open_drawer(kati, reg(till), 1_000)
    shop["w"].clock.at += timedelta(minutes=1)
    till.up = False
    return inv, inv["potato"], b


def sell(kati, till, how):
    if how == "card":
        return by_card(kati, till)
    return ok(kati.sell(reg(till), 2, 500), 201)


def arrive(shop, till, settings):
    till.up = True
    contact(till)
    work(shop["w"].app, settings)
    work(shop["w"].app, settings)


def left(inv, item):
    st = stock_of(inv, item)
    return st["qty_micro"] // KG, st["value_cents"]


def cost(inv):
    q = ok(inv["m"].get("/api/v1/inventory/reconciliation"))
    assert q["ok"], q
    return q["cogs_cents"]


@pytest.mark.parametrize("how", ["cash", "card"])
def test_goods_linked_after_the_sale_are_not_taken_for_it(shop, till, kati, settings, goods, how):
    inv, a, b = goods
    sell(kati, till, how)
    shop["w"].clock.at += timedelta(hours=2)
    link(shop, b)
    arrive(shop, till, settings)
    inv["m"] = shop["w"].admin()
    assert (left(inv, a), left(inv, b), cost(inv)) == ((8, 800), (10, 3000), 200)
    assert {p.item_id for p in central(shop, SaleConsumptionPlan)} == {a}
    assert failed_checks(shop) == []


def test_a_sale_made_after_the_change_takes_the_new_goods(shop, till, kati, settings, goods):
    inv, a, b = goods
    link(shop, b)
    shop["w"].clock.at += timedelta(minutes=1)
    sell(kati, till, "cash")
    arrive(shop, till, settings)
    inv["m"] = shop["w"].admin()
    assert (left(inv, a), left(inv, b), cost(inv)) == ((10, 1000), (8, 2400), 600)


def test_there_and_back_again_each_sale_takes_what_stood_at_its_moment(shop, till, kati, settings, goods):
    inv, a, b = goods
    for item in (b, None, a):                                  # A, then B, then not tracked, and A again
        sell(kati, till, "cash")
        shop["w"].clock.at += timedelta(minutes=3)
        link(shop, item)
        shop["w"].clock.at += timedelta(minutes=3)
    arrive(shop, till, settings)
    inv["m"] = shop["w"].admin()
    assert (left(inv, a), left(inv, b), cost(inv)) == ((8, 800), (8, 2400), 800)      # the third took nothing
    modes = [(x.mode, x.item_id) for x in sorted(central(shop, ProductStockSetting), key=lambda x: x.id)]
    assert modes == [("none", None), ("item", a), ("item", b), ("none", None), ("item", a)]
    assert failed_checks(shop) == []


def test_a_recipe_rewritten_after_the_sale_the_same_day_does_not_change_it(shop, till, kati, settings, goods):
    inv, a, _b = goods

    def recipe(qty):
        ok(shop["w"].admin().post("/api/v1/inventory/recipes", {
            "product_id": pid(shop), "valid_from": "2026-03-10", "lines": [{"item_id": a, "qty_micro": qty}]}), 201)

    link(shop, None)
    recipe(KG)
    shop["w"].clock.at += timedelta(minutes=1)
    sell(kati, till, "cash")
    shop["w"].clock.at += timedelta(minutes=3)
    recipe(3 * KG)
    arrive(shop, till, settings)
    inv["m"] = shop["w"].admin()
    assert (left(inv, a), cost(inv)) == ((8, 800), 200)
