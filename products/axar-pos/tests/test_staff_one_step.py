"""Button audit 13.12: "Lisa töötaja" is ONE server transaction.

Before: the office made three calls (create person -> grant tills -> generate PIN). When a
later call failed, the person stayed half-created (no PIN, or no tills) while the screen
showed only an error. Now POST /api/v1/admin/staff with register_ids + generate_pin saves the
person, their roles, their till grants and a generated PIN together, or nothing at all.
"""

from __future__ import annotations

from sqlalchemy import func, select
from test_auth import Client, settings, shop, world  # noqa: F401  (fixtures)
from test_office_places import manager_office
from test_pin_identity import pin_only

from axar_pos.models import AuthEvent, Staff, StaffRegisterGrant

URL = "/api/v1/admin/staff"


def counts(w):
    with w.app.state.session_factory() as s:
        return (s.scalar(select(func.count()).select_from(Staff)),
                s.scalar(select(func.count()).select_from(StaffRegisterGrant)))


def test_person_grants_and_pin_are_saved_together_and_the_pin_works(shop):
    w, adm = shop["w"], shop["adm"]
    r = adm.post(URL, {"display_name": "Uus Kassapidaja", "roles": [{"role": "cashier", "location_id": shop["loc"]}],
                       "register_ids": [shop["reg"]], "generate_pin": True})
    assert r.status_code == 201, r.text
    body = r.json()
    pin = body["pin"]
    assert pin.isascii() and pin.isdigit() and len(pin) == 4
    assert body["register_ids"] == [shop["reg"]] and body["has_pin"] and body["pin_indexed"]
    # The PIN opens this device's till at once - no second step needed.
    me = Client(w.c, pin_only(w, shop["dev"], pin).json()["token"], shop["dev"]).get("/api/v1/auth/me").json()
    assert me["staff_id"] == body["id"] and me["register_id"] == shop["reg"]
    # Shown once: the list never carries it, and the audit names no PIN.
    listed = {x["id"]: x for x in adm.get(URL).json()}[body["id"]]
    assert "pin" not in listed and listed["register_ids"] == [shop["reg"]]
    with w.app.state.session_factory() as s:
        detail = s.scalar(select(AuthEvent.detail).where(AuthEvent.event == "staff.create")
                          .order_by(AuthEvent.id.desc()))
    assert detail == f"new={body['id']} roles=['cashier'] registers=[{shop['reg']}] pin=generated"


def test_an_empty_till_list_means_no_till_not_every_till(shop):
    w, adm = shop["w"], shop["adm"]
    r = adm.post(URL, {"display_name": "Ootel", "roles": [{"role": "cashier", "location_id": shop["loc"]}],
                       "register_ids": [], "generate_pin": True})
    assert r.status_code == 201, r.text
    assert r.json()["register_ids"] == []
    assert pin_only(w, shop["dev"], r.json()["pin"]).status_code == 401          # #81: explicit grants only


def test_a_refused_grant_saves_nobody(shop):
    w, adm = shop["w"], shop["adm"]
    other_place_till = w.ids[("t-a", "L2", "R1")]
    before = counts(w)
    cases = [
        ([other_place_till], 422),                      # no role at that place
        ([999999], 404),                                # no such till
        ([w.ids[("t-b", "L1", "R1")]], 404),            # another tenant's till
    ]
    for regs, status in cases:
        r = adm.post(URL, {"display_name": "Pooleli", "roles": [{"role": "cashier", "location_id": shop["loc"]}],
                           "register_ids": regs, "generate_pin": True})
        assert r.status_code == status, (regs, r.text)
    # A switched-off till is refused too.
    assert adm.put(f"/api/v1/admin/registers/{w.ids[('t-a', 'L1', 'R2')]}", {"active": False}).status_code == 200
    r = adm.post(URL, {"display_name": "Pooleli", "roles": [{"role": "cashier", "location_id": shop["loc"]}],
                       "register_ids": [w.ids[("t-a", "L1", "R2")]], "generate_pin": True})
    assert r.status_code == 422, r.text
    assert counts(w) == before
    assert "Pooleli" not in {x["display_name"] for x in adm.get(URL).json()}


def test_duplicate_name_saves_nothing_and_says_why(shop):
    w, adm = shop["w"], shop["adm"]
    before = counts(w)
    r = adm.post(URL, {"display_name": "Kati", "roles": [{"role": "cashier", "location_id": shop["loc"]}],
                       "register_ids": [shop["reg"]], "generate_pin": True})
    assert r.status_code == 409, r.text
    assert counts(w) == before


def test_location_manager_may_add_only_at_own_place(shop, world):
    w = shop["w"]
    mgr = manager_office(shop, world, shop["manager"])
    r = mgr.post(URL, {"display_name": "Mardi uus", "roles": [{"role": "cashier", "location_id": shop["loc"]}],
                       "register_ids": [shop["reg"]], "generate_pin": True})
    assert r.status_code == 201, r.text
    before = counts(w)
    l2 = w.ids[("t-a", "L2")]
    r = mgr.post(URL, {"display_name": "Võõras", "roles": [{"role": "cashier", "location_id": l2}],
                       "register_ids": [w.ids[("t-a", "L2", "R1")]], "generate_pin": True})
    assert r.status_code == 403, r.text
    assert counts(w) == before


def test_mixed_or_half_requests_are_refused(shop):
    w, adm = shop["w"], shop["adm"]
    before = counts(w)
    role = [{"role": "cashier", "location_id": shop["loc"]}]
    for body in ({"display_name": "X", "roles": role, "generate_pin": True},                          # no tills named
                 {"display_name": "X", "roles": role, "register_ids": [shop["reg"]]},                  # grants, no PIN
                 {"display_name": "X", "roles": role, "register_ids": [], "generate_pin": True, "pin": "4711"},
                 {"display_name": "X", "roles": role, "register_ids": [0], "generate_pin": True}):
        assert adm.post(URL, body).status_code == 422, body
    assert counts(w) == before


def test_a_till_cannot_add_staff(shop):
    r = shop["till"].post(URL, {"display_name": "X", "roles": [{"role": "cashier", "location_id": shop["loc"]}],
                                "register_ids": [], "generate_pin": True})
    assert r.status_code in (401, 403), r.text


def test_a_drawn_pin_that_is_taken_is_drawn_again_without_a_half_saved_person(shop, monkeypatch):
    w, adm = shop["w"], shop["adm"]
    role = [{"role": "cashier", "location_id": shop["loc"]}]
    assert adm.post(URL, {"display_name": "Vana", "pin": "5829", "roles": role}).status_code == 201
    before = counts(w)
    digits = iter("5829" + "7304")              # first draw collides, second is free
    from axar_pos import auth
    monkeypatch.setattr(auth.secrets, "choice", lambda seq: next(digits))
    r = adm.post(URL, {"display_name": "Uus", "roles": role, "register_ids": [shop["reg"]], "generate_pin": True})
    assert r.status_code == 201, r.text
    assert r.json()["pin"] == "7304"
    assert counts(w) == (before[0] + 1, before[1] + 1)                # exactly one person, one grant
