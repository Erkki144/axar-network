"""#27 first slice: OFFICE creates and edits places (locations) and their tills (registers).

Real identity (password + TOTP, PIN tills), SQLite and PostgreSQL with the non-owner RLS role.
A new place is tenant-wide (owner / tenant-wide manager); a place's manager may rename it and
add / rename / switch off its tills. Codes are permanent and unique per tenant (case-insensitive);
a till is switched off, never deleted, and not while its drawer is open. Every change is audited.
"""

from __future__ import annotations

import json

from sqlalchemy import select

from axar_pos.models import AuthEvent, Location, Register
from test_auth import MGR_PW, open_drawer, settings, shop, world  # noqa: F401  (fixtures)


def manager_office(shop, world, staff_id, login="mart"):
    secret = shop["adm"].put(f"/api/v1/admin/staff/{staff_id}/credentials",
                             {"login": login, "password": MGR_PW}).json()["totp_secret"]
    return world.admin(login=login, password=MGR_PW, secret=secret)


def audits(world, event):
    with world.app.state.session_factory() as s:
        return [json.loads(a.detail) for a in s.scalars(select(AuthEvent).where(AuthEvent.event == event)
                                                        .order_by(AuthEvent.id))]


def test_owner_sets_up_a_new_place_with_tills_and_sells_there(shop, world):
    adm = shop["adm"]
    r = adm.post("/api/v1/admin/locations", {"code": "L3", "name": "Sadama kohvik"})
    assert r.status_code == 201, r.text
    loc = r.json()["id"]
    r1 = adm.post("/api/v1/admin/registers", {"location_id": loc, "code": "L3R1", "name": "Sadama kassa 1"})
    r2 = adm.post("/api/v1/admin/registers", {"location_id": loc, "code": "L3R2", "name": "Sadama kassa 2"})
    assert r1.status_code == r2.status_code == 201, (r1.text, r2.text)
    assert r1.json() == {"id": r1.json()["id"], "code": "L3R1", "name": "Sadama kassa 1", "active": True,
                         "location_id": loc, "receipt_prefix": None}

    places = adm.get("/api/v1/admin/locations").json()
    assert places["can_add_location"] is True
    mine = next(p for p in places["locations"] if p["id"] == loc)
    assert [(x["code"], x["name"]) for x in mine["registers"]] == [("L3R1", "Sadama kassa 1"),
                                                                   ("L3R2", "Sadama kassa 2")]
    assert {x["code"] for x in adm.get("/api/v1/admin/registers").json()} >= {"L3R1", "L3R2"}

    # The new till really works: a cashier there, a device enrolled on it, a cash sale, reload.
    world.ids[("t-a", "L3")], world.ids[("t-a", "L3", "R1")] = loc, r1.json()["id"]
    kai = world.staff(adm, "Kai", [("cashier", loc)], "5162")
    till = world.till(world.device(adm, loc="L3", reg="R1"), kai, "5162")
    open_drawer(till, r1.json()["id"])
    sale = till.sell(r1.json()["id"], qty=2, tendered=500)
    assert sale.status_code == 201, sale.text
    assert sale.json()["total_cents"] == 500

    assert audits(world, "location.created") == [{"location_id": loc, "code": "L3", "name": "Sadama kohvik"}]
    assert [a["code"] for a in audits(world, "register.created")] == ["L3R1", "L3R2"]


def test_codes_are_unique_per_tenant_case_insensitive_but_free_across_tenants(shop, world):
    adm = shop["adm"]
    assert adm.post("/api/v1/admin/locations", {"code": "l1", "name": "Topelt"}).status_code == 409
    assert adm.post("/api/v1/admin/registers", {"location_id": shop["loc"], "code": "l1r1",
                                                "name": "Topelt"}).status_code == 409
    b = world.admin(tenant="t-b")
    assert b.post("/api/v1/admin/locations", {"code": "L2", "name": "B teine koht"}).status_code == 201
    # Input rules: blank names, odd codes and unknown fields are refused, nothing written.
    for body in ({"code": "", "name": "x"}, {"code": "L 9", "name": "x"}, {"code": "L9", "name": "   "},
                 {"code": "L9", "name": "x\ny"}, {"code": "L9", "name": "x", "price_list_id": 1},
                 {"code": "X" * 33, "name": "x"}):
        assert adm.post("/api/v1/admin/locations", body).status_code == 422, body
    with world.app.state.session_factory() as s:
        assert s.scalar(select(Location).where(Location.code == "L9")) is None


def test_rename_place_and_till_and_switch_a_till_off_and_on(shop, world):
    adm, loc = shop["adm"], shop["loc"]
    r2 = world.ids[("t-a", "L1", "R2")]
    assert adm.put(f"/api/v1/admin/locations/{loc}", {"name": "Vanalinna kohvik"}).json()["name"] == "Vanalinna kohvik"
    r = adm.put(f"/api/v1/admin/registers/{r2}", {"name": "Terrassi kassa"})
    assert r.status_code == 200 and r.json()["name"] == "Terrassi kassa" and r.json()["active"] is True
    assert adm.put(f"/api/v1/admin/registers/{r2}", {"active": False}).json()["active"] is False
    # A switched-off till is gone from the floor and the grant list, but stays in the office list.
    assert r2 not in [x["id"] for x in adm.get("/api/v1/admin/registers").json()]
    l1 = next(p for p in adm.get("/api/v1/admin/locations").json()["locations"] if p["id"] == loc)
    assert {x["id"]: x["active"] for x in l1["registers"]}[r2] is False
    assert adm.put(f"/api/v1/admin/registers/{r2}", {"active": True}).json()["active"] is True
    assert r2 in [x["id"] for x in adm.get("/api/v1/admin/registers").json()]
    changed = audits(world, "register.changed")
    assert [(c["before"]["active"], c["after"]["active"]) for c in changed] == [(True, True), (True, False),
                                                                                (False, True)]
    assert audits(world, "location.changed")[0]["after"] == "Vanalinna kohvik"


def test_a_till_with_an_open_drawer_cannot_be_switched_off(shop, world):
    adm, reg = shop["adm"], shop["reg"]
    open_drawer(shop["till"], reg)
    r = adm.put(f"/api/v1/admin/registers/{reg}", {"active": False})
    assert r.status_code == 409, r.text
    with world.app.state.session_factory() as s:
        assert s.get(Register, reg).active is True
    assert shop["till"].sell(reg).status_code == 201                    # the till keeps selling


def test_location_manager_may_run_own_place_but_not_add_places_or_touch_others(shop, world):
    mgr = manager_office(shop, world, shop["manager"])                  # manager of L1 only
    loc1, loc2 = shop["loc"], world.ids[("t-a", "L2")]
    assert mgr.post("/api/v1/admin/locations", {"code": "L7", "name": "Uus"}).status_code == 403
    assert mgr.post("/api/v1/admin/registers", {"location_id": loc2, "code": "L2R9", "name": "x"}).status_code == 403
    assert mgr.put(f"/api/v1/admin/locations/{loc2}", {"name": "x"}).status_code == 403
    assert mgr.put(f"/api/v1/admin/registers/{world.ids[('t-a', 'L2', 'R1')]}", {"active": False}).status_code == 403
    own = mgr.post("/api/v1/admin/registers", {"location_id": loc1, "code": "L1R3", "name": "Kassa 3"})
    assert own.status_code == 201, own.text
    assert mgr.put(f"/api/v1/admin/locations/{loc1}", {"name": "Minu koht"}).status_code == 200
    view = mgr.get("/api/v1/admin/locations").json()
    assert view["can_add_location"] is False and [p["id"] for p in view["locations"]] == [loc1]
    with world.app.state.session_factory() as s:
        assert s.scalar(select(Location).where(Location.code == "L7")) is None
        assert s.get(Location, loc2).name == "t-a L2"


def test_tenant_wide_manager_may_add_a_place(shop, world):
    mart = world.staff(shop["adm"], "Mari", [("manager", None)], "6274")
    office = manager_office(shop, world, mart, login="mari")
    assert office.post("/api/v1/admin/locations", {"code": "L5", "name": "Viies"}).status_code == 201


def test_till_and_other_tenant_cannot_touch_places(shop, world):
    till, loc, reg = shop["till"], shop["loc"], shop["reg"]
    for call in (lambda c: c.post("/api/v1/admin/locations", {"code": "L8", "name": "x"}),
                 lambda c: c.post("/api/v1/admin/registers", {"location_id": loc, "code": "Z1", "name": "x"}),
                 lambda c: c.put(f"/api/v1/admin/registers/{reg}", {"active": False}),
                 lambda c: c.get("/api/v1/admin/locations")):
        assert call(till).status_code in (401, 403), "the till (PIN) realm never runs the office"
    b = world.admin(tenant="t-b")
    assert b.put(f"/api/v1/admin/locations/{loc}", {"name": "x"}).status_code == 404
    assert b.put(f"/api/v1/admin/registers/{reg}", {"active": False}).status_code == 404
    assert b.post("/api/v1/admin/registers", {"location_id": loc, "code": "BX", "name": "x"}).status_code == 404
    assert all(p["id"] != loc for p in b.get("/api/v1/admin/locations").json()["locations"])
    with world.app.state.session_factory() as s:
        assert s.get(Register, reg).active is True and s.get(Location, loc).name == "t-a L1"
