"""Button audit G8 (15.12): warehouses from the office (real identity; SQLite + PostgreSQL).

A place adds its own extra warehouse and decides which one its sales take stock from; it cannot
touch another place's warehouses. Every change is logged; a change that changes nothing is not."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from axar_pos.models import AuthEvent
from test_auth import settings, shop, world  # noqa: F401  (fixtures)
from test_office_places import manager_office


@pytest.fixture
def places(shop, world):
    adm = shop["adm"]
    w1 = adm.post("/api/v1/inventory/warehouses", {"location_id": shop["loc"], "code": "W1", "name": "Köögi ladu",
                                                   "is_default": True}).json()["id"]
    harbour = adm.post("/api/v1/admin/locations", {"code": "SADAM", "name": "Sadama kohvik"}).json()
    return {"adm": adm, "w1": w1, "harbour": harbour["id"], "hw": harbour["warehouses"][0]["id"]}


def events(world, name):
    with world.app.state.session_factory() as s:
        return [json.loads(e.detail) for e in s.scalars(select(AuthEvent).where(AuthEvent.event == name)
                                                        .order_by(AuthEvent.id))]


def defaults(cl):
    return {w["id"]: w["is_default"] for w in cl.get("/api/v1/inventory/warehouses").json()}


def test_a_place_adds_a_warehouse_and_chooses_where_sales_take_stock(places, shop, world):
    mgr = manager_office(shop, world, shop["manager"])                 # manager of L1 only
    assert [x["id"] for x in mgr.get("/api/v1/inventory/locations").json()] == [shop["loc"]]
    owner_sees = {x["id"] for x in places["adm"].get("/api/v1/inventory/locations").json()}
    assert {shop["loc"], places["harbour"]} <= owner_sees and len(owner_sees) > 1
    r = mgr.post("/api/v1/inventory/warehouses", {"location_id": shop["loc"], "code": "KYLM", "name": "Külmladu"})
    assert r.status_code == 201, r.text
    cold = r.json()["id"]
    assert events(world, "stock.warehouse_created")[-1]["code"] == "KYLM"
    assert mgr.put(f"/api/v1/inventory/warehouses/{cold}", {"is_default": True}).status_code == 200
    d = defaults(places["adm"])
    assert (d[places["w1"]], d[cold], d[places["hw"]]) == (False, True, True)     # the harbour keeps its own
    assert mgr.put(f"/api/v1/inventory/warehouses/{cold}", {"name": "Külmkamber"}).json()["name"] == "Külmkamber"
    changes = events(world, "stock.warehouse_changed")
    assert [(c["was"], c["now"]) for c in changes] == [
        ({"name": "Külmladu", "is_default": False}, {"name": "Külmladu", "is_default": True}),
        ({"name": "Külmladu", "is_default": True}, {"name": "Külmkamber", "is_default": True})]
    assert mgr.put(f"/api/v1/inventory/warehouses/{cold}", {"is_default": True}).status_code == 200
    assert len(events(world, "stock.warehouse_changed")) == 2                     # nothing changed: no log


def test_refusals_change_nothing(places, shop, world):
    mgr = manager_office(shop, world, shop["manager"])
    assert mgr.post("/api/v1/inventory/warehouses", {"location_id": places["harbour"], "code": "X",
                                                     "name": "X"}).status_code == 403       # not L1's place
    assert mgr.put(f"/api/v1/inventory/warehouses/{places['hw']}", {"is_default": True}).status_code == 403
    assert mgr.put(f"/api/v1/inventory/warehouses/{places['hw']}", {"name": "Minu"}).status_code == 403
    adm = places["adm"]
    assert adm.put(f"/api/v1/inventory/warehouses/{places['w1']}", {"is_default": False}).status_code == 422
    assert adm.put(f"/api/v1/inventory/warehouses/{places['w1']}", {"name": ""}).status_code == 422
    assert adm.post("/api/v1/inventory/warehouses", {"location_id": shop["loc"], "code": "W1",
                                                     "name": "Teine"}).status_code == 409      # code taken
    assert adm.put("/api/v1/inventory/warehouses/999999", {"name": "X"}).status_code == 404
    assert world.admin(tenant="t-b").put(f"/api/v1/inventory/warehouses/{places['w1']}",
                                         {"name": "X"}).status_code == 404
    assert shop["till"].put(f"/api/v1/inventory/warehouses/{places['w1']}", {"name": "X"}).status_code in (401, 403)
    whs = {w["id"]: (w["name"], w["is_default"]) for w in adm.get("/api/v1/inventory/warehouses").json()}
    assert whs[places["w1"]] == ("Köögi ladu", True) and whs[places["hw"]][1] is True
    assert events(world, "stock.warehouse_changed") == []
