"""Office invoice log with real sessions: the till (PIN realm) never reaches it, a place's
manager sees only their own place, another company sees nothing. SQLite and PostgreSQL."""

from __future__ import annotations

from urllib.parse import urlencode

from test_auth import MGR_PW, open_drawer, settings, shop, world  # noqa: F401  (fixtures)

DAY = "2026-03-10"


def path(**params):
    return f"/api/v1/admin/sales?{urlencode({'date_from': DAY, 'date_to': DAY, **params})}"


def manager_office(shop, world, staff_id, login="mart"):
    secret = shop["adm"].put(f"/api/v1/admin/staff/{staff_id}/credentials",
                             {"login": login, "password": MGR_PW}).json()["totp_secret"]
    return world.admin(login=login, password=MGR_PW, secret=secret)


def test_till_is_refused_and_a_place_manager_sees_only_their_own_place(shop, world):
    adm = shop["adm"]
    till, reg1 = shop["till"], shop["reg"]
    open_drawer(till, reg1)
    assert till.sell(reg1).status_code == 201

    # A second place's till sells too.
    loc2 = world.ids[("t-a", "L2")]
    reg2 = world.ids[("t-a", "L2", "R1")]
    kai = world.staff(adm, "Kai", [("cashier", loc2)], "5162")
    till2 = world.till(world.device(adm, loc="L2", reg="R1", name="Kassa L2"), kai, "5162")
    open_drawer(till2, reg2)
    assert till2.sell(reg2).status_code == 201

    # The till (PIN realm) never reaches the office invoice log.
    r = till.get(path())
    assert r.status_code == 403 and r.json()["error"] == "wrong_realm"

    # The owner sees both places; the manager of L1 sees only L1 and cannot ask for L2.
    both = adm.get(path()).json()
    assert both["total"] == 2 and len(both["sales"]) == 2
    mgr = manager_office(shop, world, shop["manager"])
    mine = mgr.get(path()).json()
    assert mine["total"] == 1 and [x["register"]["id"] for x in mine["sales"]] == [reg1]
    assert mgr.get(path(location_id=loc2)).status_code == 403
    assert mgr.get(path(register_id=reg2)).status_code == 403
    assert mgr.get(path(register_id=reg1)).status_code == 200
    other = world.admin(tenant="t-b")
    assert other.get(path()).json()["total"] == 0
    assert other.get(path(register_id=reg1)).status_code == 404


def test_batch_series_respects_the_same_place_scope_as_single_read(shop, world):
    adm = shop["adm"]
    till, reg1 = shop["till"], shop["reg"]
    open_drawer(till, reg1)
    assert till.sell(reg1).status_code == 201
    url = "/api/v1/admin/locations?include_series=true"
    assert till.get(url).status_code == 403
    mgr = manager_office(shop, world, shop["manager"])
    regs = [r for place in mgr.get(url).json()["locations"] for r in place["registers"]]
    assert reg1 in {r["id"] for r in regs}
    assert world.ids[("t-a", "L2", "R1")] not in {r["id"] for r in regs}
    for reg in regs:
        assert reg["series"] == mgr.get(f"/api/v1/admin/registers/{reg['id']}/receipt-series").json()
    other = world.admin(tenant="t-b")
    assert all(r["id"] != reg1 for place in other.get(url).json()["locations"] for r in place["registers"])
    assert all("series" not in r for place in adm.get("/api/v1/admin/locations").json()["locations"]
               for r in place["registers"])
