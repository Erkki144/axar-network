"""F112: a person's name, roles, places and tills are changed in the office; it stays the same person."""

import json
import re
import threading
from datetime import timedelta

import pytest
from sqlalchemy import select
from test_auth import OWNER_PW, Client, open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_office_places import manager_office
from test_pin_identity import pin_only

from axar_pos import auth, authority
from axar_pos.db import bind_tenant
from axar_pos.models import Device, PermissionSnapshot, Staff, StaffRole

URL = "/api/v1/admin/staff"


ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def person(adm, sid):
    p = next(x for x in adm.get(URL).json() if x["id"] == sid)
    return {**p, "roles": sorted(p["roles"], key=str)}


def change(adm, sid, seen=None, **new):
    p = seen or person(adm, sid)
    return adm.put(f"{URL}/{sid}", {k: new.get(k, p[k]) for k in ("display_name", "roles", "register_ids", "version")})


def role(name, loc):
    return {"role": name, "location_id": loc}


@pytest.fixture
def liis(shop):
    r = shop["adm"].post(URL, {"display_name": "Lis", "roles": [role("cashier", shop["loc"])],
                               "register_ids": [shop["reg"]], "generate_pin": True})
    assert r.status_code == 201, r.text
    return r.json()


def test_a_promotion_and_a_corrected_name_keep_the_pin_and_the_open_session(shop, liis):
    w, adm = shop["w"], shop["adm"]
    till = Client(w.c, pin_only(w, shop["dev"], liis["pin"]).json()["token"], shop["dev"])
    assert till.get("/api/v1/auth/me").json()["roles"] == ["cashier"]
    r = change(adm, liis["id"], display_name="  Liis   Tamm ", roles=[role("manager", shop["loc"])])
    assert r.status_code == 200, r.text
    assert (r.json()["display_name"], r.json()["roles"]) == ("Liis Tamm", [role("manager", shop["loc"])])
    me = till.get("/api/v1/auth/me").json()                       # the same session, at its next request
    assert (me["staff_id"], me["display_name"], me["roles"]) == (liis["id"], "Liis Tamm", ["manager"])
    assert pin_only(w, shop["dev"], liis["pin"]).status_code == 200
    log = {e["event"]: e["detail_text"] for e in adm.get("/api/v1/admin/auth-events").json()}
    assert log["staff.renamed"] == "kellele: Liis Tamm · endine nimi: Lis"
    assert log["staff.roles_set"] == "kellele: Liis Tamm · enne: kassapidaja (t-a L1) · rollid: juhataja (t-a L1)"


def test_a_move_to_another_place_ends_the_work_at_the_old_one_at_once(shop, liis):
    w, adm = shop["w"], shop["adm"]
    l2, r2 = w.ids[("t-a", "L2")], w.ids[("t-a", "L2", "R1")]
    old = Client(w.c, pin_only(w, shop["dev"], liis["pin"]).json()["token"], shop["dev"])
    there = w.device(adm, loc="L2")
    assert pin_only(w, there, liis["pin"]).status_code == 401
    # the old till may not stay behind without a role there
    assert change(adm, liis["id"], roles=[role("waiter", l2)]).status_code == 422
    assert change(adm, liis["id"], roles=[role("waiter", l2)], register_ids=[r2]).status_code == 200
    assert old.get("/api/v1/auth/me").status_code == 401
    assert pin_only(w, shop["dev"], liis["pin"]).status_code == 401
    assert pin_only(w, there, liis["pin"]).status_code == 200


def test_a_receipt_printed_again_keeps_the_name_of_its_day(shop, liis):
    w, adm = shop["w"], shop["adm"]
    till = Client(w.c, pin_only(w, shop["dev"], liis["pin"]).json()["token"], shop["dev"])
    assert change(adm, liis["id"], display_name="Liis").status_code == 200
    open_drawer(till, shop["reg"])

    def sale():
        r = till.sell(shop["reg"])
        assert r.status_code == 201, r.text
        return f"/api/v1/sales/{r.json()['id']}/receipt.txt"

    first = sale()
    before = till.get(first).text
    assert "Liis" in before
    for name in ('Liis "Lii" Õun', "Liis Kask"):
        w.clock.at += timedelta(minutes=1)
        assert change(adm, liis["id"], display_name=name).status_code == 200
        assert till.get(first).text == before
        w.clock.at += timedelta(minutes=1)
        assert name in till.get(sale()).text


def test_losing_the_managers_role_ends_the_office_login_for_good(shop, world):
    w, adm = shop["w"], shop["adm"]
    mgr = manager_office(shop, world, shop["manager"])
    assert mgr.get("/api/v1/auth/me").status_code == 200 and person(adm, shop["manager"])["login"]
    keep = person(adm, shop["manager"])["roles"]
    assert change(adm, shop["manager"], roles=[role("cashier", shop["loc"])]).status_code == 200
    assert mgr.get("/api/v1/auth/me").status_code == 401
    assert person(adm, shop["manager"])["login"] is None
    assert change(adm, shop["manager"], roles=keep).status_code == 200      # promoted again: no old password
    assert not person(adm, shop["manager"])["has_back_office_login"]
    with w.app.state.session_factory() as s:
        st = s.get(Staff, shop["manager"])
        assert (st.password_hash, st.totp_secret_enc) == (None, None)


def test_who_may_change_whom_is_the_same_as_when_adding(shop, world, liis):
    w, adm = shop["w"], shop["adm"]
    mgr = manager_office(shop, world, shop["manager"])                       # of L1 only
    l2 = w.ids[("t-a", "L2")]
    seen = person(adm, liis["id"])
    assert change(mgr, liis["id"], seen, display_name="Liisi").status_code == 200
    seen = person(adm, liis["id"])
    for roles in ([role("manager", None)], [role("cashier", l2)], [role("owner", None)]):
        assert change(mgr, liis["id"], seen, roles=roles, register_ids=[]).status_code == 403, roles
    owner = next(x for x in adm.get(URL).json() if x["roles"][0]["role"] == "owner")
    assert change(mgr, owner["id"], owner, display_name="Mina").status_code == 403
    assert change(adm, liis["id"], roles=[role("cashier", shop["loc"]), role("cashier", l2)]).status_code == 200
    both = person(adm, liis["id"])
    assert change(mgr, liis["id"], both, roles=[role("cashier", shop["loc"])]).status_code == 403
    # another company: neither its people nor its places and tills exist here
    other = w.admin("t-b")
    assert change(other, liis["id"], both).status_code == 404
    assert change(adm, liis["id"], roles=[role("cashier", w.ids[("t-b", "L1")])]).status_code == 404
    assert change(adm, liis["id"], register_ids=[w.ids[("t-b", "L1", "R1")]]).status_code == 404
    assert shop["till"].put(f"{URL}/{liis['id']}", {}).status_code in (401, 403)
    assert person(adm, liis["id"]) == both


def test_nobody_changes_their_own_roles_but_the_name_may_be_corrected(shop):
    adm = shop["adm"]
    me = next(x for x in adm.get(URL).json() if x["roles"][0]["role"] == "owner")
    r = change(adm, me["id"], roles=[role("manager", None)])
    assert (r.status_code, r.json()["message"]) == (403, "you cannot change your own roles")
    assert change(adm, me["id"], display_name="Omanik Ise").status_code == 200


def test_an_older_picture_a_taken_name_and_a_leaver_change_nothing(shop, liis):
    adm = shop["adm"]
    seen = person(adm, liis["id"])
    assert change(adm, liis["id"], display_name="Kati").status_code == 409             # a colleague
    assert change(adm, liis["id"], display_name="Kati", roles=[role("kitchen", shop["loc"])], register_ids=[]).status_code == 409
    assert change(adm, liis["id"], display_name=" \t ").status_code == 422
    assert person(adm, liis["id"]) == seen
    assert change(adm, liis["id"], roles=[role("kitchen", shop["loc"])]).status_code == 200
    now = person(adm, liis["id"])
    assert change(adm, liis["id"], seen, roles=[role("manager", shop["loc"])]).status_code == 409
    assert person(adm, liis["id"]) == now
    assert change(adm, liis["id"], seen, roles=[role("kitchen", shop["loc"])]).status_code == 200   # the answer was lost
    count = len(adm.get("/api/v1/admin/auth-events").json())
    assert change(adm, liis["id"]).status_code == 200                                 # nothing new: nothing written
    assert len(adm.get("/api/v1/admin/auth-events").json()) == count
    assert adm.post(f"{URL}/{liis['id']}/deactivate").status_code == 200
    assert change(adm, liis["id"], display_name="Tagasi").status_code == 422


def test_the_tills_permission_list_follows_the_change(shop, liis, settings):
    w, adm = shop["w"], shop["adm"]
    with w.app.state.session_factory() as s:
        bind_tenant(s, "t-a")
        dev = s.scalar(select(Device.id).where(Device.register_id == shop["reg"]))
        authority.for_device(s, tenant_id="t-a", device_id=dev, secret_key=settings.secret_key, now=w.clock())
    w.clock.at += timedelta(minutes=1)
    assert change(adm, liis["id"], roles=[role("kitchen", shop["loc"])]).status_code == 200
    with w.app.state.session_factory() as s:
        bind_tenant(s, "t-a")
        rows = s.scalars(select(PermissionSnapshot).where(PermissionSnapshot.device_id == dev)
                         .order_by(PermissionSnapshot.version)).all()
        roles = [json.loads(x.body)["staff"][liis["id"]]["roles"] for x in rows]
    assert roles == [["cashier"], ["kitchen"]]


def test_two_owners_removing_each_other_at_once_leave_one_owner(shop, settings):
    w, adm = shop["w"], shop["adm"]
    a = next(x for x in adm.get(URL).json() if x["roles"][0]["role"] == "owner")
    b = adm.post(URL, {"display_name": "Teine omanik", "roles": [role("owner", None)]}).json()
    secret = adm.put(f"{URL}/{b['id']}/credentials", {"login": "teine", "password": OWNER_PW}).json()["totp_secret"]
    second = w.admin(login="teine", secret=secret)
    seen = {x["id"]: x for x in adm.get(URL).json()}
    gate, got = threading.Barrier(2), {}

    def go(who, target):
        gate.wait()
        got[target] = change(who, target, seen[target], roles=[role("manager", None)]).status_code

    ts = [threading.Thread(target=go, args=x) for x in ((adm, b["id"]), (second, a["id"]))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(got.values())[0] == 200 and sorted(got.values())[1] in (401, 403), got
    left = [x["id"] for x in (second if got[a["id"]] == 200 else adm).get(URL).json() if role("owner", None) in x["roles"]]
    assert left == [b["id"] if got[a["id"]] == 200 else a["id"]]


def test_an_owner_whose_rights_changed_while_waiting_changes_nobody(shop, monkeypatch):
    """The race above, in a fixed order: the second owner's request has passed the login check already."""
    w, adm = shop["w"], shop["adm"]
    a = next(x for x in adm.get(URL).json() if x["roles"][0]["role"] == "owner")
    b = adm.post(URL, {"display_name": "Teine omanik", "roles": [role("owner", None)]}).json()
    secret = adm.put(f"{URL}/{b['id']}/credentials", {"login": "teine", "password": OWNER_PW}).json()["totp_secret"]
    second = w.admin(login="teine", secret=secret)
    seen, real, late = {x["id"]: x for x in adm.get(URL).json()}, auth._lock_managed, []

    def lock(s, who, staff_id):
        if who.staff_id == b["id"] and not late:
            s.rollback()                                   # SQLite: let the other one write
            late.append(change(adm, b["id"], seen[b["id"]], roles=[role("manager", None)]).status_code)
            bind_tenant(s, "t-a")
        return real(s, who, staff_id)

    monkeypatch.setattr(auth, "_lock_managed", lock)
    assert change(second, a["id"], seen[a["id"]], roles=[role("manager", None)]).status_code == 403
    assert late == [200] and role("owner", None) in person(adm, a["id"])["roles"]
    assert second.post(f"{URL}/{a['id']}/deactivate").status_code == 403


def test_roles_taken_away_and_given_again_leave_no_right_behind(shop, liis):
    """The rows stay in the database (the app may not delete them); an ended one is nobody's right."""
    w, adm = shop["w"], shop["adm"]
    l1, l2 = shop["loc"], w.ids[("t-a", "L2")]
    three = [role("cashier", l1), role("manager", l1), role("waiter", l2)]
    for roles in (three, [role("kitchen", l1)], [role("cashier", None), role("cashier", None)], three, [role("cashier", l1)]):
        assert change(adm, liis["id"], roles=roles).status_code == 200, roles
        assert person(adm, liis["id"])["roles"] == sorted({str(x): x for x in roles}.values(), key=str)
    till = Client(w.c, pin_only(w, shop["dev"], liis["pin"]).json()["token"], shop["dev"])
    assert till.get("/api/v1/auth/me").json()["roles"] == ["cashier"]
    with w.app.state.session_factory() as s:
        bind_tenant(s, "t-a")
        rows = s.scalars(select(StaffRole.role).where(StaffRole.staff_id == liis["id"])).all()
    assert sorted(rows) == ["cashier", "ended", "ended"]
    assert change(adm, liis["id"], roles=[role("ended", None)]).status_code == 422


# ---------------------------------------------------------------- F124: somebody who left comes back


def back(adm, sid, **kw):
    return adm.post(f"{URL}/{sid}/return", **kw)


def test_a_person_who_left_comes_back_as_the_same_person_with_a_new_pin(shop, liis):
    w, adm = shop["w"], shop["adm"]
    old = Client(w.c, pin_only(w, shop["dev"], liis["pin"]).json()["token"], shop["dev"])
    was = person(adm, liis["id"])
    assert adm.post(f"{URL}/{liis['id']}/deactivate").status_code == 200
    w.staff(adm, "Uus", [("cashier", shop["loc"])], liis["pin"])                   # the free PIN went to a colleague
    r = back(adm, liis["id"])
    assert r.status_code == 200, r.text
    assert r.json()["pin"] != liis["pin"]
    assert person(adm, liis["id"]) == was                                          # name, roles, tills, active
    assert old.get("/api/v1/auth/me").status_code == 401                           # the session of then stays ended
    me = pin_only(w, shop["dev"], r.json()["pin"])
    assert me.status_code == 200
    till = Client(w.c, me.json()["token"], shop["dev"])
    assert till.get("/api/v1/auth/me").json()["staff_id"] == liis["id"]
    held = Client(w.c, pin_only(w, shop["dev"], liis["pin"]).json()["token"], shop["dev"])
    assert held.get("/api/v1/auth/me").json()["display_name"] == "Uus"
    assert back(adm, liis["id"]).status_code == 409                                # a second press by somebody else
    assert pin_only(w, shop["dev"], r.json()["pin"]).status_code == 200            # does not kill the PIN just handed over
    log = adm.get("/api/v1/admin/auth-events").json()
    assert [e["detail_text"] for e in log if e["event"] == "staff.return"] == ["kellele: Lis"]
    told = ID.sub("", str([{k: v for k, v in e.items() if k != "at"} for e in log]))  # random ids and the year may hold the same digits
    assert r.json()["pin"] not in told


def test_an_old_office_password_does_not_come_back_with_the_person(shop, world):
    w, adm = shop["w"], shop["adm"]
    mgr = manager_office(shop, world, shop["manager"])
    assert adm.post(f"{URL}/{shop['manager']}/deactivate").status_code == 200
    assert back(adm, shop["manager"]).status_code == 200
    assert mgr.get("/api/v1/auth/me").status_code == 401
    now = person(adm, shop["manager"])
    assert (now["active"], now["login"], now["has_back_office_login"]) == (True, None, False)
    with w.app.state.session_factory() as s:
        st = s.get(Staff, shop["manager"])
        assert (st.password_hash, st.totp_secret_enc) == (None, None)


def test_who_may_bring_whom_back(shop, world, liis):
    w, adm = shop["w"], shop["adm"]
    mgr = manager_office(shop, world, shop["manager"])                             # of L1 only
    there = w.staff(adm, "Teises kohas", [("cashier", w.ids[("t-a", "L2")])], "7305")
    boss = adm.post(URL, {"display_name": "Teine omanik", "roles": [role("owner", None)]}).json()["id"]
    for sid in (liis["id"], there, boss):
        assert adm.post(f"{URL}/{sid}/deactivate").status_code == 200
    assert back(mgr, there).status_code == 403
    assert back(mgr, boss).status_code == 403
    assert back(w.admin("t-b"), liis["id"]).status_code == 404
    assert back(shop["till"], liis["id"]).status_code in (401, 403)
    assert not any(person(adm, x)["active"] for x in (liis["id"], there, boss))
    assert back(mgr, liis["id"]).status_code == 200


def test_a_pin_that_is_taken_is_drawn_again_and_a_lost_answer_brings_back_once(shop, liis, monkeypatch):
    w, adm = shop["w"], shop["adm"]
    w.staff(adm, "Hoidja", [("cashier", shop["loc"])], "7305")
    assert adm.post(f"{URL}/{liis['id']}/deactivate").status_code == 200
    digits = iter("7305" "8264")
    monkeypatch.setattr(auth.secrets, "choice", lambda _: next(digits))
    key = {"X-Form-Key": "return-0001"}
    first = back(adm, liis["id"], headers=key)
    assert (first.status_code, first.json()["pin"]) == (200, "8264"), first.text
    again = back(adm, liis["id"], headers=key)
    assert (again.status_code, again.json()["pin"], again.json()["active"]) == (200, None, True)
    monkeypatch.undo()
    assert pin_only(w, shop["dev"], "8264").status_code == 200
    log = [e["event"] for e in adm.get("/api/v1/admin/auth-events").json()]
    assert log.count("staff.return") == 1


def test_two_managers_bringing_one_person_back_at_once_make_one_pin(shop, liis):
    w, adm = shop["w"], shop["adm"]
    assert adm.post(f"{URL}/{liis['id']}/deactivate").status_code == 200
    gate, got = threading.Barrier(2), []

    def go():
        gate.wait()
        got.append(back(adm, liis["id"]))

    ts = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(r.status_code for r in got) == [200, 409], [r.text for r in got]
    pin = next(r.json()["pin"] for r in got if r.status_code == 200)
    assert pin_only(w, shop["dev"], pin).status_code == 200


def test_the_tills_permission_list_knows_when_the_person_was_away(shop, liis, settings):
    w, adm = shop["w"], shop["adm"]
    with w.app.state.session_factory() as s:
        bind_tenant(s, "t-a")
        dev = s.scalar(select(Device.id).where(Device.register_id == shop["reg"]))
        authority.for_device(s, tenant_id="t-a", device_id=dev, secret_key=settings.secret_key, now=w.clock())
    for step in ("deactivate", "return"):
        w.clock.at += timedelta(minutes=1)
        assert adm.post(f"{URL}/{liis['id']}/{step}").status_code == 200
    with w.app.state.session_factory() as s:
        bind_tenant(s, "t-a")
        bodies = [json.loads(x.body)["staff"].get(liis["id"]) for x in s.scalars(
            select(PermissionSnapshot).where(PermissionSnapshot.device_id == dev).order_by(PermissionSnapshot.version))]
    assert [bool(x and x["till"]) for x in bodies] == [True, False, True]
    assert bodies[0]["credential"] != bodies[2]["credential"]                      # the till asks for the new PIN
