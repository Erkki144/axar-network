"""#60 S1: write-off and stocktake rights with real sessions (SQLite + PostgreSQL)."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select

from axar_pos.models import StockMovement
from test_auth import settings, shop, world  # noqa: F401  (fixtures)
from test_office_places import manager_office

KG = 1_000_000


def test_real_identity_cashier_is_refused_and_a_place_manager_stays_in_own_warehouse(shop, world):
    """Real sessions (demo identity lets every role through): a till cashier may neither write
    off nor count; the manager of L1 cannot touch the harbour place's warehouse."""
    adm = shop["adm"]
    w1 = adm.post("/api/v1/inventory/warehouses", {"location_id": shop["loc"], "code": "W1", "name": "Ladu",
                                                   "is_default": True}).json()["id"]
    harbour = adm.post("/api/v1/admin/locations", {"code": "SADAM", "name": "Sadama kohvik"}).json()
    w2 = harbour["warehouses"][0]["id"]
    item = adm.post("/api/v1/inventory/items", {"sku": "OAD", "name": "Kohvioad", "kind": "ingredient",
                                                "uom": "kg"}).json()["id"]

    def wo(cl, wh):
        return cl.post("/api/v1/inventory/write-offs", {"warehouse_id": wh, "reason": "spoiled",
                                                        "lines": [{"item_id": item, "qty_micro": KG}]},
                       {"Idempotency-Key": str(uuid.uuid4())})

    till = shop["till"]
    assert wo(till, w1).status_code in (401, 403)
    assert till.post("/api/v1/inventory/counts", {"warehouse_id": w1}).status_code in (401, 403)
    assert till.get("/api/v1/inventory/counts").status_code in (401, 403)
    mgr = manager_office(shop, world, shop["manager"])                   # manager of L1 only
    assert wo(mgr, w2).status_code == 403
    assert mgr.post("/api/v1/inventory/counts", {"warehouse_id": w2}).status_code == 403
    foreign = adm.post("/api/v1/inventory/counts", {"warehouse_id": w2}).json()
    assert mgr.get(f"/api/v1/inventory/counts/{foreign['id']}").status_code == 403
    assert mgr.post(f"/api/v1/inventory/counts/{foreign['id']}/post").status_code == 403
    assert all(c["warehouse_id"] == w1 for c in mgr.get("/api/v1/inventory/counts").json())
    assert wo(mgr, w1).status_code == 201                                # own place: allowed
    c = mgr.post("/api/v1/inventory/counts", {"warehouse_id": w1})
    assert c.status_code == 201, c.text
    with world.app.state.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(StockMovement).where(
            StockMovement.warehouse_id == w2)) == 0
