"""The product card's stock part (owner 25.12): a ready item made and linked in one step, a recipe only
where one exists, and who changed what a sale takes. Runs on SQLite and PostgreSQL."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import func, select

from axar_pos.models import AuthEvent, Item, Product
from test_inventory import KG
from test_sell_stock_item import pieces, r9, run, shop  # noqa: F401  (fixture)

PATH = "/api/v1/inventory/sell-item"


def make(shop, product="cola", name="Cola pudel", group_id=None, **kw):
    return shop["m"].post(PATH, {"product_id": shop[product], "item_id": None,
                                 "new_item": {"name": name, "group_id": group_id}, **kw})


def card(shop, product="cola"):
    return shop["m"].get(f"/api/v1/catalog/products/{shop[product]}").json()


def items(shop):
    return {x["sku"]: x for x in shop["m"].get("/api/v1/inventory/items").json()}


def trail(shop, event):
    with shop["app"].state.session_factory() as s:
        return s.scalar(select(func.count()).select_from(AuthEvent).where(AuthEvent.event == event))


def test_a_ready_item_is_made_linked_and_sold_in_one_step(shop):  # noqa: F811
    group = shop["m"].post("/api/v1/inventory/item-groups", {"name": "Joogid laos"}).json()["id"]
    version = card(shop)["version"]
    made, linked = trail(shop, "stock.item_created"), trail(shop, "stock.offer_linked")
    r = make(shop, group_id=group)
    assert r.status_code == 200, r.text
    it = items(shop)["COLA"]
    assert (it["name"], it["kind"], it["uom"], it["group_id"]) == ("Cola pudel", "resale", "pcs", group)
    assert (r.json()["stock_mode"], r.json()["stock_item_id"]) == ("item", it["id"])
    assert r.json()["version"] == version + 1 == card(shop)["version"]        # an open card can follow it
    assert (trail(shop, "stock.item_created"), trail(shop, "stock.offer_linked")) == (made + 1, linked + 1)
    shop["a"].sell([("COLA", 3)], 1000)
    run(shop)
    shop["COLA"] = it["id"]
    assert pieces(shop, "COLA")[0] == -3 and r9(shop)["status"] == "ok"


def test_the_same_request_twice_or_at_once_makes_one_item(shop):  # noqa: F811
    with ThreadPoolExecutor(2) as pool:
        codes = sorted(pool.map(lambda _: make(shop).status_code, range(2)))
    assert codes == [200, 409] and make(shop).status_code == 409
    assert [x for x in items(shop) if x == "COLA"] == ["COLA"] and card(shop)["stock_mode"] == "item"


def test_a_refused_step_leaves_neither_item_nor_link(shop, b):  # noqa: F811
    before = (set(items(shop)), card(shop)["stock_mode"], card(shop)["version"], trail(shop, "stock.item_created"))
    assert make(shop, group_id=999).status_code == 404
    assert make(shop, name="   ").status_code == 422
    assert shop["m"].post(PATH, {"product_id": shop["cola"], "item_id": shop["bottle"],
                                 "new_item": {"name": "X"}}).status_code == 422      # one or the other
    other = b.as_role("manager").post(PATH, {"product_id": shop["cola"], "item_id": None, "new_item": {"name": "X"}})
    assert other.status_code == 404
    assert (set(items(shop)), card(shop)["stock_mode"], card(shop)["version"],
            trail(shop, "stock.item_created")) == before


def test_stock_can_be_switched_off_and_a_recipe_only_on_when_there_is_one(shop):  # noqa: F811
    url = f"/api/v1/catalog/products/{shop['supp']}"

    def mode(value):
        return shop["m"].put(url, {"version": card(shop, "supp")["version"], "stock_mode": value})

    r = mode("recipe")                                        # its first sale would stop the whole stock queue
    assert r.status_code == 422 and card(shop, "supp")["stock_mode"] == "none"
    assert shop["m"].post("/api/v1/inventory/recipes", {
        "product_id": shop["supp"], "valid_from": shop["clock"]().date().isoformat(),
        "lines": [{"item_id": shop["potato"], "qty_micro": KG // 5}]}).status_code == 201
    linked = trail(shop, "stock.offer_linked")
    start = pieces_micro(shop)
    shop["a"].sell([("SUPP", 1)], 5000)
    run(shop)
    assert pieces_micro(shop) == start - KG // 5
    assert mode("none").status_code == 200 and trail(shop, "stock.offer_linked") == linked + 1
    shop["a"].sell([("SUPP", 1)], 5000)
    run(shop)
    assert pieces_micro(shop) == start - KG // 5              # nothing more is taken, the earlier sale stays
    assert mode("recipe").status_code == 200
    shop["a"].sell([("SUPP", 1)], 5000)
    run(shop)
    assert pieces_micro(shop) == start - 2 * (KG // 5) and r9(shop)["status"] == "ok"


def pieces_micro(shop):  # noqa: F811
    return next(x for x in shop["m"].get("/api/v1/inventory/stock").json() if x["item_id"] == shop["potato"])["qty_micro"]


def test_another_company_may_use_the_same_number(shop, b):  # noqa: F811
    assert make(shop).status_code == 200
    with shop["app"].state.session_factory() as s:
        s.add(Product(tenant_id="t-b", sku="COLA", name="B cola", price_cents=100))
        s.commit()
        pid = s.scalar(select(Product.id).where(Product.tenant_id == "t-b", Product.sku == "COLA"))
    r = b.as_role("manager").post(PATH, {"product_id": pid, "item_id": None, "new_item": {"name": "B cola"}})
    assert r.status_code == 200
    with shop["app"].state.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(Item).where(Item.sku == "COLA")) == 2
