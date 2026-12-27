"""Who may correct goods and suppliers (real identity; SQLite + PostgreSQL)."""

from __future__ import annotations

from test_auth import settings, shop, world  # noqa: F401  (fixtures)
from test_office_places import audits, manager_office


def test_only_somebody_of_the_whole_company_corrects_goods_and_suppliers(shop, world):  # noqa: F811
    """Every outlet sees the name, so it is the same right as for a rename from a file."""
    adm = shop["adm"]
    seen = {"sku": "JAHU", "name": "Jahu", "kind": "ingredient", "group_id": None}
    sup = {"code": "TALU", "name": "Talu"}
    path = f"/api/v1/inventory/items/{adm.post('/api/v1/inventory/items', {**seen, 'uom': 'kg'}).json()['id']}"
    sup_path = f"/api/v1/inventory/suppliers/{adm.post('/api/v1/inventory/suppliers', sup).json()['id']}"
    body, sup_body = {**seen, "name": "Nisujahu", "was": seen}, {**sup, "name": "Talu OÜ", "was": sup}
    place_manager = manager_office(shop, world, shop["manager"])
    assert place_manager.get("/api/v1/inventory/items").status_code == 200
    for who in (shop["till"], place_manager):
        assert who.put(path, body).status_code in (401, 403)
        assert who.put(sup_path, sup_body).status_code in (401, 403)
    assert place_manager.put(path, body).status_code == 403 == place_manager.put(f"{path}/in-use", {"active": False}).status_code
    assert shop["till"].put(f"{path}/in-use", {"active": False}).status_code in (401, 403)
    assert [x["name"] for x in adm.get("/api/v1/inventory/items").json()] == ["Jahu"]
    assert audits(world, "stock.item_changed") == [] == audits(world, "stock.supplier_changed")
    assert adm.put(path, body).status_code == 200 and adm.put(sup_path, sup_body).status_code == 200
    assert len(audits(world, "stock.item_changed")) == 1 == len(audits(world, "stock.supplier_changed"))
