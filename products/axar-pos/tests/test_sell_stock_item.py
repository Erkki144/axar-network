"""Button audit G8 part 2 (15.12): a menu offer sells a ready stock item, set up from the office.

- the offer takes ONE piece per sale; the link can be changed and removed, and is audited;
- linking an offer later never turns the reconciliation red for sales made before the link;
- a refused link changes nothing; another company sees nothing.
Runs on SQLite and PostgreSQL (AXAR_TEST_PG)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from axar_pos import worker
from axar_pos.models import AuthEvent, Product
from test_inventory import KG, deliver, recipe

PRICE = 250


@pytest.fixture
def shop(a, app, settings, clock):
    m = a.as_role("manager")
    with app.state.session_factory() as s:
        s.add_all([Product(tenant_id="t-a", sku="COLA", name="Cola 0,5 l", price_cents=PRICE),
                   Product(tenant_id="t-a", sku="SUPP", name="Kartulisupp", price_cents=1240)])
        s.commit()
    loc = next(r for r in a.get("/api/v1/registers").json() if r["code"] == "R1")["location"]["id"]
    wh = m.post("/api/v1/inventory/warehouses", {"location_id": loc, "code": "W1", "name": "Ladu", "is_default": True})

    def item(sku, kind, uom):
        return m.post("/api/v1/inventory/items", {"sku": sku, "name": sku, "kind": kind, "uom": uom}).json()["id"]

    inv = {"a": a, "m": m, "app": app, "settings": settings, "clock": clock, "wh": wh.json()["id"],
           "potato": item("POTATO", "ingredient", "kg"), "bottle": item("BOTTLE", "resale", "pcs"),
           "old": item("OLD-BOTTLE", "ingredient", "pcs"),          # what the office made of every new item before
           "cheese": item("CHEESE", "resale", "kg"),
           "sup": m.post("/api/v1/inventory/suppliers", {"code": "FARM", "name": "Talu OÜ"}).json()["id"],
           "supp": a.product_id("SUPP"), "cola": a.product_id("COLA")}
    deliver(inv, extra_lines=[{"item_id": inv[k], "qty_micro": 24 * KG, "net_cents": 2400, "vat_rate_bp": 2400}
                              for k in ("bottle", "old")])
    a.open_drawer(10_000)
    return inv


def run(shop):
    worker.run_once(shop["app"].state.request_factory, shop["settings"], "t")


def link(shop, item_id, product="cola", **kw):
    return shop["m"].post("/api/v1/inventory/sell-item", {"product_id": shop[product], "item_id": item_id, **kw})


def pieces(shop, item):
    row = next(x for x in shop["m"].get("/api/v1/inventory/stock").json() if x["item_id"] == shop[item])
    return row["qty_micro"] // KG, row["value_cents"]


def r9(shop):
    rep = shop["m"].get("/api/v1/admin/reconciliation").json()
    return next(c for c in rep["checks"] if c["check"] == "R9.stock_consumption")


def test_linking_later_does_not_turn_earlier_mixed_sales_red(shop):
    """A soup (recipe) and a cola (not yet tracked) on one receipt; the cola is linked afterwards.
    The sale is correct as it was: before, R9 reported it as a partly consumed sale."""
    recipe(shop, per_portion=200_000)
    assert shop["a"].sell([("SUPP", 1), ("COLA", 2)], 2000).status_code == 201
    run(shop)
    assert r9(shop)["status"] == "ok"
    shop["clock"].at += timedelta(minutes=5)
    assert link(shop, shop["bottle"]).status_code == 200
    assert r9(shop)["status"] == "ok", r9(shop)
    shop["clock"].at += timedelta(minutes=5)
    assert shop["a"].sell([("SUPP", 1), ("COLA", 2)], 2000).status_code == 201
    run(shop)
    assert r9(shop)["status"] == "ok", r9(shop)
    assert pieces(shop, "bottle") == (22, 2200)                 # only the sale after the link took bottles


def test_a_sale_after_the_link_that_took_no_stock_is_still_found(shop):
    """The check above must not hide a real loss: movements removed behind the system's back are reported."""
    from sqlalchemy import text
    recipe(shop, per_portion=200_000)
    assert link(shop, shop["bottle"]).status_code == 200
    shop["clock"].at += timedelta(minutes=5)
    assert shop["a"].sell([("SUPP", 1), ("COLA", 2)], 2000).status_code == 201
    run(shop)
    with shop["app"].state.admin_engine.begin() as c:          # the app role may not delete movements
        n = c.execute(text("DELETE FROM stock_movements WHERE kind='sale_consumption' AND item_id=:i"),
                      {"i": shop["bottle"]}).rowcount
    assert n == 1
    assert r9(shop)["status"] == "fail"


def test_link_change_unlink_and_audit(shop, app):
    v0 = next(p for p in shop["a"].get("/api/v1/products").json() if p["sku"] == "COLA")["version"]
    r = link(shop, shop["bottle"])
    assert r.status_code == 200 and (r.json()["stock_mode"], r.json()["stock_item_id"]) == ("item", shop["bottle"])
    assert link(shop, shop["bottle"]).status_code == 200                      # the same again changes nothing
    till = next(p for p in shop["a"].get("/api/v1/products").json() if p["sku"] == "COLA")
    assert (till["stock_mode"], till["version"]) == ("item", v0 + 1)          # the tills hear about it once
    r = link(shop, None)
    assert r.status_code == 200 and (r.json()["stock_mode"], r.json()["stock_item_id"]) == ("none", None)
    assert shop["a"].sell([("COLA", 1)], 1000).status_code == 201
    run(shop)
    assert pieces(shop, "bottle") == (24, 2400)                               # unlinked: nothing is taken
    with app.state.session_factory() as s:
        assert len(s.scalars(select(AuthEvent).where(AuthEvent.event == "stock.offer_linked")).all()) == 2


def test_recipe_offer_can_switch_to_stock_item_and_back_to_its_recipe(shop):
    recipe(shop, per_portion=200_000)
    assert link(shop, shop["bottle"], product="supp").json()["stock_mode"] == "item"
    back = link(shop, None, product="supp").json()
    assert (back["stock_mode"], back["stock_item_id"]) == ("recipe", None)    # its recipe was never deleted
    assert shop["a"].sell([("SUPP", 1)], 2000).status_code == 201
    run(shop)
    row = next(x for x in shop["m"].get("/api/v1/inventory/stock").json() if x["item_id"] == shop["potato"])
    assert row["qty_micro"] == 9_800_000
    assert pieces(shop, "bottle") == (24, 2400)


def test_an_item_made_as_ingredient_needs_an_explicit_yes(shop):
    r = link(shop, shop["old"])
    assert r.status_code == 422
    assert link(shop, shop["old"], as_resale=True).status_code == 200
    kinds = {i["id"]: i["kind"] for i in shop["m"].get("/api/v1/inventory/items").json()}
    assert kinds[shop["old"]] == "resale"
    assert shop["a"].sell([("COLA", 3)], 1000).status_code == 201
    run(shop)
    assert pieces(shop, "old") == (21, 2100)


def test_only_pieces_can_be_sold_one_to_one(shop):
    """One cola must never take one KILOGRAM of something."""
    r = link(shop, shop["cheese"])
    assert r.status_code == 422 and "piece" in r.json()["message"]
    assert next(o for o in shop["m"].get("/api/v1/inventory/offers").json()
                if o["id"] == shop["cola"])["stock_mode"] == "none"


def test_catalog_cannot_set_item_mode_without_an_item(shop):
    """Such a product would stop the stock queue at its first sale."""
    card = shop["m"].get(f"/api/v1/catalog/products/{shop['cola']}").json()
    r = shop["m"].put(f"/api/v1/catalog/products/{shop['cola']}", {"version": card["version"], "stock_mode": "item"})
    assert r.status_code == 422, r.text


def test_repeating_the_sale_or_the_refund_moves_stock_once(shop, app, settings):
    """Lost answer: the till sends the same sale and the same refund again (same keys), and the worker
    runs again. 24 bottles - 3 sold + 1 back = 22, at € 1.00 each."""
    assert link(shop, shop["bottle"]).status_code == 200
    a, m = shop["a"], shop["m"]
    first, again = a.sell([("COLA", 3)], 1000, key="sale-key-1"), a.sell([("COLA", 3)], 1000, key="sale-key-1")
    assert (first.status_code, again.status_code) == (201, 200) and first.json()["id"] == again.json()["id"]
    run(shop)
    run(shop)
    assert pieces(shop, "bottle") == (21, 2100)
    body = {"register_id": a.register_id(), "reason": "pudel avamata",
            "lines": [{"line_no": 1, "quantity": 1, "disposition": "restock"}]}
    path = f"/api/v1/sales/{first.json()['id']}/refunds"
    codes = [m.post(path, body, headers={"Idempotency-Key": "refund-key-1"}).status_code for _ in range(2)]
    assert codes == [201, 200]
    run(shop)
    run(shop)
    assert pieces(shop, "bottle") == (22, 2200)
    card = m.get(f"/api/v1/inventory/items/{shop['bottle']}/card").json()
    assert [(x["kind"], x["qty_micro"] // KG) for x in card] == [("receipt", 24), ("sale_consumption", -3),
                                                                ("refund_restock", 1)]
    assert r9(shop)["status"] == "ok"


def test_another_company_cannot_link(shop, b):
    r = b.as_role("manager").post("/api/v1/inventory/sell-item", {"product_id": shop["cola"], "item_id": shop["bottle"]})
    assert r.status_code == 404
    own = b.product_id("B-SECRET")                      # its own product with our item
    r = b.as_role("manager").post("/api/v1/inventory/sell-item", {"product_id": own, "item_id": shop["bottle"]})
    assert r.status_code == 404
    assert next(o for o in shop["m"].get("/api/v1/inventory/offers").json()
                if o["id"] == shop["cola"])["stock_mode"] == "none"
