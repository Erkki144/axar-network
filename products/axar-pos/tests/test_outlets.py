"""Outlets and tills created in the office (zero-to-sale journey): a new
outlet gets its default warehouse at once; a new till can be bound to a device
and sells at once; scope and realms hold."""

from __future__ import annotations

from sqlalchemy import select
from test_auth import MGR_PW, settings, shop, world  # noqa: F401  (fixtures)

from axar_pos.models import AuthEvent, Warehouse


def test_owner_adds_an_outlet_and_a_till_and_a_device_sells_there(shop):
    w, adm = shop["w"], shop["adm"]
    r = adm.post("/api/v1/admin/locations", {"name": "Sadama kohvik"})
    assert r.status_code == 201, r.text
    loc = r.json()
    assert loc["code"].startswith("L") and loc["registers"] == []
    r = adm.post(f"/api/v1/admin/locations/{loc['id']}/registers", {"name": "Sadama kassa"})
    assert r.status_code == 201, r.text
    reg = r.json()
    listed = {o["name"]: o for o in adm.get("/api/v1/admin/locations").json()}
    assert [x["name"] for x in listed["Sadama kohvik"]["registers"]] == ["Sadama kassa"]
    with w.app.state.session_factory() as s:
        wh = s.scalar(select(Warehouse).where(Warehouse.location_id == loc["id"]))
        assert wh is not None and wh.is_default          # a sale there has a stock source
        assert s.scalar(select(AuthEvent.id).where(AuthEvent.event == "outlet.create")) is not None
    # A cashier with a role at the new outlet logs in there with the PIN alone.
    code = adm.post("/api/v1/admin/enrollment-codes", {"location_id": loc["id"], "register_id": reg["id"],
                                                       "device_name": "Sadama kassa"}).json()["code"]
    dev = w.c.post("/api/v1/auth/devices/enroll", json={"code": code}).json()["device_token"]
    staff = w.staff(adm, "Sadamatöötaja", [("cashier", loc["id"])], "5821")
    r = w.c.post("/api/v1/auth/pin-login", json={"pin": "5821"}, headers={"X-Device-Token": dev})
    assert r.status_code == 200, r.text
    me = w.c.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {r.json()['token']}",
                                             "X-Device-Token": dev}).json()
    assert me["register_id"] == reg["id"] and me["staff_id"] == staff


def test_names_are_required_and_codes_are_unique(shop):
    adm = shop["adm"]
    assert adm.post("/api/v1/admin/locations", {"name": ""}).status_code == 422
    assert adm.post("/api/v1/admin/locations", {"name": "X", "code": "L1"}).status_code == 422
    a = adm.post("/api/v1/admin/locations", {"name": "A"}).json()
    b = adm.post("/api/v1/admin/locations", {"name": "B"}).json()
    assert a["code"] != b["code"]
    r1 = adm.post(f"/api/v1/admin/locations/{a['id']}/registers", {"name": "K"}).json()
    r2 = adm.post(f"/api/v1/admin/locations/{b['id']}/registers", {"name": "K"}).json()
    assert r1["code"] != r2["code"]
    assert adm.post("/api/v1/admin/locations/999999/registers", {"name": "K"}).status_code == 404


def test_location_manager_adds_tills_only_at_home_and_no_outlets(shop):
    w, adm = shop["w"], shop["adm"]
    l1, l2 = w.ids[("t-a", "L1")], w.ids[("t-a", "L2")]
    secret = adm.put(f"/api/v1/admin/staff/{shop['manager']}/credentials",
                     {"login": "mart", "password": MGR_PW}).json()["totp_secret"]
    mgr = w.admin(login="mart", password=MGR_PW, secret=secret)
    assert mgr.post(f"/api/v1/admin/locations/{l1}/registers", {"name": "Kassa 3"}).status_code == 201
    assert mgr.post(f"/api/v1/admin/locations/{l2}/registers", {"name": "Kassa X"}).status_code == 403
    assert mgr.post("/api/v1/admin/locations", {"name": "Uus"}).status_code == 403
    # Other tenants are invisible.
    b_loc = w.ids[("t-b", "L1")]
    assert adm.post(f"/api/v1/admin/locations/{b_loc}/registers", {"name": "K"}).status_code == 404


def test_the_till_cannot_manage_outlets(shop):
    till = shop["till"]
    for method, path in (("get", "/api/v1/admin/locations"), ("post", "/api/v1/admin/locations")):
        r = till.get(path) if method == "get" else till.post(path, {"name": "X"})
        assert r.status_code == 403 and r.json()["error"] == "wrong_realm", (path, r.text)
