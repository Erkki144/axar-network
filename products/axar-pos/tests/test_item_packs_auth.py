"""P1: pack rights with real sessions (the demo identity lets every role through). SQLite + PostgreSQL."""

from __future__ import annotations

from test_auth import settings, shop, world  # noqa: F401  (fixtures)

KG = 1_000_000


def test_a_till_session_can_neither_create_change_nor_look_up_packs(shop):
    adm, till = shop["adm"], shop["till"]
    item = adm.post("/api/v1/inventory/items", {"sku": "OAD", "name": "Kohvioad", "kind": "ingredient",
                                                "uom": "kg"}).json()["id"]
    pack = adm.post(f"/api/v1/inventory/items/{item}/packs", {"name": "Kott 1 kg", "qty_micro": KG,
                                                              "barcode": "4740000000024"})
    assert pack.status_code == 201, pack.text
    assert till.post(f"/api/v1/inventory/items/{item}/packs", {"name": "X", "qty_micro": KG}).status_code in (401, 403)
    assert till.put(f"/api/v1/inventory/packs/{pack.json()['id']}", {"active": False}).status_code in (401, 403)
    assert till.get("/api/v1/inventory/packs/lookup?barcode=4740000000024").status_code in (401, 403)
    assert till.get(f"/api/v1/inventory/items/{item}/packs").status_code in (401, 403)
    left = adm.get(f"/api/v1/inventory/items/{item}/packs?include_inactive=true").json()
    assert [(p["name"], p["active"]) for p in left] == [("Kott 1 kg", True)]   # nothing changed
