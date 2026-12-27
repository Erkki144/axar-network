"""F107 (PRIME 26.12): a till's sale that reaches the centre after the office changed what the product takes
from stock. The goods left the shelf when the sale was made, so what was linked THEN is taken.

An enrolled till with real identity and the centre. A: 10 pcs for 10 €, B: 10 pcs for 30 €; two sold from A.
Right: A 8 pcs / 8 €, B 10 pcs / 30 €, cost 2 €. Before: A 10 / 10 €, B 8 / 24 €, cost 6 €."""

from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import timedelta
from threading import Event

import pytest
from sqlalchemy import text
from test_auth import open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_drawer_sync import deliver as contact
from test_edge_login import KATI, MART
from test_edge_setup import central, code_for, make_till, till  # noqa: F401 - fixtures
from test_inventory import KG, deliver, stock_of
from test_offline_refund_stock import setup_stock
from test_till_bills import by_card, failed_checks, reg
from test_till_refund_stock import pid, refund, work

from axar_pos import inventory, services
from axar_pos.db import make_engine
from axar_pos.models import DeviceInbox, Product, ProductStockSetting, SaleConsumptionPlan, SalesWarehouseSetting, Warehouse


def ok(r, code=200):
    assert r.status_code == code, r.text
    return r.json()


def rewrite(settings, app, sql):
    """Straight in the database, by its owner: the application itself may not change these rows."""
    engine = make_engine(settings.admin_database_url) if settings.admin_database_url else app.state.engine
    with engine.begin() as c:
        c.execute(text(sql))


def link(shop, item_id):
    ok(shop["w"].admin().post("/api/v1/inventory/sell-item", {"product_id": pid(shop), "item_id": item_id}))


@pytest.fixture
def packs(shop):
    inv, _ = setup_stock(shop["adm"], shop["loc"], pid(shop))                 # A = PACK, 10 pcs for 10 €
    b = ok(shop["adm"].post("/api/v1/inventory/items",
                            {"sku": "PACK-B", "name": "Teine pakk", "kind": "resale", "uom": "pcs"}), 201)["id"]
    deliver({**inv, "potato": b}, doc_no="B", qty=10 * KG, net=3000)
    return inv, inv["potato"], b


@pytest.fixture
def kati(shop, till, packs):
    """At a till enrolled after the goods were set up: it knows that it sells a sealed pack."""
    assert till.enroll(code_for(shop)).status_code == 201
    till.unlock(MART)
    return till.unlock(KATI)


@pytest.fixture
def goods(shop, till, kati, packs):
    open_drawer(kati, reg(till), 1_000)
    shop["w"].clock.at += timedelta(minutes=1)
    till.up = False
    return packs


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


def test_a_link_repeated_with_its_form_key_is_not_a_second_change(shop, till, kati, settings, goods):
    """F116 with F107: the answer about linking B was lost, A was linked back, and then the first press came again."""
    inv, a, b = goods
    adm, body, key = shop["w"].admin(), {"product_id": pid(shop), "item_id": b}, {"X-Form-Key": "seos-kaduma-lainud"}

    def press():
        return ok(adm.post("/api/v1/inventory/sell-item", body, headers=key))

    first = press()
    shop["w"].clock.at += timedelta(minutes=3)
    link(shop, a)
    shop["w"].clock.at += timedelta(minutes=3)
    assert press() == first
    shop["w"].clock.at += timedelta(minutes=3)
    sell(kati, till, "cash")
    arrive(shop, till, settings)
    inv["m"] = shop["w"].admin()
    assert (left(inv, a), left(inv, b), cost(inv)) == ((8, 800), (10, 3000), 200)
    modes = [(x.mode, x.item_id) for x in sorted(central(shop, ProductStockSetting), key=lambda x: x.id)]
    assert modes == [("none", None), ("item", a), ("item", b), ("item", a)]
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


def test_the_reconciliation_shows_a_sale_that_took_other_goods_than_were_linked(shop, till, kati, settings, goods):
    """The arithmetic of a wrong item balances too (PRIME 26.12: R9 and R10 were green), so R9 asks the history."""
    inv, a, b = goods
    sell(kati, till, "cash")
    shop["w"].clock.at += timedelta(hours=2)
    link(shop, b)
    till.up = True
    contact(till)
    # the plan as the centre made it until 26.12
    rewrite(settings, shop["w"].app, f"UPDATE sale_consumption_plans SET item_id = {b}")
    work(shop["w"].app, settings)
    checks = {c["check"]: c for c in ok(shop["w"].admin().get("/api/v1/admin/reconciliation"))["checks"]}
    r9 = checks["R9.stock_consumption"]
    assert (r9["status"], r9["pending_count"], r9["pending"][0]["lines"]) == ("warning", 1, [1]), r9


def r9(shop):
    checks = {c["check"]: c for c in ok(shop["w"].admin().get("/api/v1/admin/reconciliation"))["checks"]}
    return checks["R9.stock_consumption"]


def upgrade(settings, shop):
    """The histories as the upgrade begins them: what stands now, known from now on."""
    app, now = shop["w"].app, shop["w"].clock().strftime("%Y-%m-%d %H:%M:%S.000000")
    zone = "+00" if settings.admin_database_url else ""
    rewrite(settings, app, "DELETE FROM product_stock_settings")
    rewrite(settings, app, "DELETE FROM sales_warehouse_settings")
    rewrite(settings, app, "INSERT INTO product_stock_settings (tenant_id, product_id, mode, item_id, since) "
            f"SELECT tenant_id, id, stock_mode, stock_item_id, '{now}{zone}' FROM products")
    rewrite(settings, app, "INSERT INTO sales_warehouse_settings (tenant_id, location_id, warehouse_id, since) "
            f"SELECT tenant_id, location_id, id, '{now}{zone}' FROM warehouses WHERE is_default")


def test_sales_taken_before_the_history_began_are_not_called_wrong(shop, till, kati, settings, goods):
    _inv, _a, b = goods
    sell(kati, till, "cash")
    arrive(shop, till, settings)                               # taken from A, rightly
    shop["w"].clock.at += timedelta(minutes=5)
    link(shop, b)
    upgrade(settings, shop)
    shop["w"].clock.at += timedelta(minutes=5)
    link(shop, None)
    assert r9(shop)["status"] == "ok"


def test_a_sale_made_before_the_history_and_arriving_after_it_is_shown_as_not_proven(shop, till, kati, settings, goods):
    inv, a, _b = goods
    sell(kati, till, "cash")
    shop["w"].clock.at += timedelta(minutes=5)
    upgrade(settings, shop)
    arrive(shop, till, settings)
    inv["m"] = shop["w"].admin()
    assert (left(inv, a), cost(inv)) == ((8, 800), 200)        # the best that is known, and said to be no more
    found = r9(shop)
    assert (found["status"], found["pending_count"]) == ("warning", 1) and "not proven" in found["pending"][0]["reason"]
    assert failed_checks(shop) == []


@pytest.mark.parametrize("how", ["cash", "card"])
def test_the_warehouse_chosen_after_the_sale_is_not_used_for_it(shop, till, kati, settings, goods, how):
    """10 pcs for 10 € in the first warehouse, 10 for 30 € in the second: two leave the first, for 2 €."""
    inv, a, _b = goods
    adm = shop["w"].admin()
    second = ok(adm.post("/api/v1/inventory/warehouses", {"location_id": shop["loc"], "code": "W2", "name": "Teine"}),
                201)["id"]
    deliver({**inv, "m": adm, "wh": second}, doc_no="W2", qty=10 * KG, net=3000)
    shop["w"].clock.at += timedelta(minutes=1)
    sell(kati, till, how)
    shop["w"].clock.at += timedelta(minutes=5)
    ok(adm.put(f"/api/v1/inventory/warehouses/{second}", {"is_default": True}))
    arrive(shop, till, settings)
    inv["m"] = shop["w"].admin()

    def by_place():
        return {x["warehouse_id"]: (x["qty_micro"] // KG, x["value_cents"])
                for x in ok(inv["m"].get("/api/v1/inventory/stock")) if x["item_id"] == a}

    assert (by_place(), cost(inv)) == ({inv["wh"]: (8, 800), second: (10, 3000)}, 200)
    assert r9(shop)["status"] == "ok"
    # the same sale, had it been planned from the warehouse of its arrival
    rewrite(settings, shop["w"].app, f"UPDATE sale_consumption_plans SET warehouse_id = {second}")
    rewrite(settings, shop["w"].app, f"UPDATE stock_movements SET warehouse_id = {second} WHERE kind = 'sale_consumption'")
    rewrite(settings, shop["w"].app, f"UPDATE sales SET stock_warehouse_id = {second}")
    assert r9(shop)["status"] == "warning" and "another warehouse" in r9(shop)["pending"][0]["reason"]


def test_a_change_with_an_older_clock_still_comes_after_the_one_before_it(shop, goods):
    """Two people at once: the one who read the clock first may get the lock last. The later change stands."""
    _inv, a, b = goods
    link(shop, b)
    with shop["w"].app.state.session_factory.begin() as s:
        inventory.sell_item(s, "t-a", product_id=pid(shop), item_id=None, now=shop["w"].clock() - timedelta(minutes=2))
    rows = sorted(central(shop, ProductStockSetting), key=lambda x: x.id)
    assert [x.item_id for x in rows] == [None, a, b, None] and rows[-1].since == rows[-2].since
    with shop["w"].app.state.session_factory() as s:
        p = s.get(Product, pid(shop))
        assert services.stock_source_at(s, "t-a", p, shop["w"].clock())[1] == "none"


def test_many_choosing_the_warehouse_at_once_leave_one_choice_and_the_same_history(shop, goods):
    adm = shop["w"].admin()
    more = [ok(adm.post("/api/v1/inventory/warehouses", {"location_id": shop["loc"], "code": f"W{n}", "name": f"W{n}"}),
               201)["id"] for n in range(2, 6)]
    with ThreadPoolExecutor(4) as pool:
        codes = list(pool.map(lambda n: adm.put(f"/api/v1/inventory/warehouses/{more[n % 4]}",
                                                {"is_default": True}).status_code, range(12)))
    assert codes == [200] * 12
    [now] = [w["id"] for w in ok(adm.get("/api/v1/inventory/warehouses"))
             if w["is_default"] and w["location_id"] == shop["loc"]]
    rows = sorted(central(shop, SalesWarehouseSetting, SalesWarehouseSetting.location_id == shop["loc"]), key=lambda x: x.id)
    assert rows[-1].warehouse_id == now and all(x.warehouse_id != y.warehouse_id for x, y in zip(rows, rows[1:]))


def test_two_new_sales_warehouses_at_once_leave_one(shop, goods):
    """The second person's choice waits for the first one's, and stands after it."""
    make, now, began = shop["w"].app.state.session_factory, shop["w"].clock(), Event()

    def new(s, code):
        return inventory.create_warehouse(s, "t-a", location_id=shop["loc"], code=code, name=code, is_default=True, now=now).id

    def second():
        began.set()
        with make() as s:
            made = new(s, "Y")
            s.commit()
            return made

    with ThreadPoolExecutor(1) as pool, make() as s:
        new(s, "X")
        other = pool.submit(second)
        assert began.wait(5)
        with pytest.raises(FutureTimeout):
            other.result(timeout=1)                         # it waits
        s.commit()
        last = other.result(timeout=20)
    kept = sorted(central(shop, SalesWarehouseSetting, SalesWarehouseSetting.location_id == shop["loc"]), key=lambda x: x.id)
    assert [w.id for w in central(shop, Warehouse, Warehouse.location_id == shop["loc"]) if w.is_default] == [last]
    assert kept[-1].warehouse_id == last


def test_a_pack_put_back_at_the_till_returns_to_the_goods_it_was_sold_from(shop, till, kati, settings, goods):
    """Before, the centre judged the return by today's link and held it for the office."""
    inv, a, b = goods
    sale = sell(kati, till, "cash")["id"]
    shop["w"].clock.at += timedelta(minutes=3)
    link(shop, b)
    refund(kati, till, sale, "back-after-relink", "restock")
    arrive(shop, till, settings)
    inv["m"] = shop["w"].admin()
    assert [x.status for x in central(shop, DeviceInbox)] == ["accepted"] * len(central(shop, DeviceInbox))
    assert (left(inv, a), left(inv, b), cost(inv)) == ((9, 900), (10, 3000), 100)
    assert r9(shop)["status"] == "ok"
