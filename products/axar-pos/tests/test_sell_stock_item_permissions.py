"""Button audit G8 part 2: who may link a menu offer to a stock item (real identity; SQLite + PostgreSQL)."""

from __future__ import annotations

from sqlalchemy import select

from axar_pos.models import Product
from test_auth import settings, shop, world  # noqa: F401  (fixtures)
from test_office_places import audits, manager_office


def test_only_a_company_wide_manager_links_an_offer(shop, world):  # noqa: F811
    adm = shop["adm"]
    item = adm.post("/api/v1/inventory/items", {"sku": "BOTTLE", "name": "Pudel", "kind": "resale", "uom": "pcs"})
    with world.app.state.session_factory() as s:
        product = s.scalar(select(Product.id).where(Product.tenant_id == "t-a", Product.sku == "KOHV"))
    body = {"product_id": product, "item_id": item.json()["id"]}
    path = "/api/v1/inventory/sell-item"
    assert shop["till"].post(path, body).status_code in (401, 403)             # a till session never runs the office
    place_manager = manager_office(shop, world, shop["manager"])
    assert place_manager.get("/api/v1/inventory/items").status_code == 200      # sees the stock ...
    assert place_manager.post(path, body).status_code == 403                    # ... but the link affects every outlet
    made = {**body, "item_id": None, "new_item": {"name": "Kohvipakk"}}         # nor may they make and link one
    assert place_manager.post(path, made).status_code == 403
    assert shop["till"].post(path, made).status_code in (401, 403)
    assert [x["name"] for x in adm.get("/api/v1/inventory/items").json()] == ["Pudel"]
    assert audits(world, "stock.offer_linked") == []
    r = adm.post(path, body)
    assert r.status_code == 200 and r.json()["stock_mode"] == "item", r.text
    assert audits(world, "stock.offer_linked") == [
        {"product_id": product, "before": {"mode": "none", "item": None},
         "after": {"mode": "item", "item": item.json()["id"]}}]
