"""#81 / #255: a till that is gone never closes its shift; a manager does it in OFFICE.

Two real nodes with real identity. Expected sums are written out, not read back."""

import pytest
from test_auth import open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_drawer_sync import deliver, kati, retry, waiting  # noqa: F401 - fixture
from test_edge_login import KATI
from test_edge_setup import central, code_for, lose_the_database, make_till, till  # noqa: F401 - fixtures

from axar_pos.models import AuthEvent, Device, DeviceInbox, DrawerSession

NOTE = "kassa läks katki"


def office_close(cl, drawer, cents, note=NOTE):
    return cl.post(f"/api/v1/admin/drawers/{drawer}/close", {"counted_cents": cents, "note": note})


def revoke(shop, device):
    assert shop["w"].admin().post(f"/api/v1/admin/devices/{device}/revoke").status_code == 200


def shifts(shop):
    return central(shop, DrawerSession)


def seen(shop, cl):
    day = shop["w"].clock().date().isoformat()
    return {d["id"]: d["stranded"] for d in cl.get(f"/api/v1/admin/drawers?business_date={day}").json()["drawers"]}


def z_blockers(shop, cl):
    day = shop["w"].clock().date().isoformat()
    return cl.get(f"/api/v1/admin/day-closures/preview?location_id={shop['loc']}&business_date={day}").json()["blockers"]


def test_a_lost_tills_shift_is_closed_in_office_and_the_new_one_goes_on(shop, till, kati):  # noqa: F811
    """50,00 float + 2,50 sale; the machine dies; 52,00 is counted. The new till opens with 70,00."""
    old = till.settings.edge_device_id
    open_drawer(kati, shop["reg"], 5_000)
    assert kati.sell(shop["reg"]).status_code == 201
    assert deliver(till) == ["acked"] * 2
    lose_the_database(till)
    assert till.enroll(code_for(shop)).status_code == 201
    again = till.unlock(KATI)
    open_drawer(again, shop["reg"], 7_000)
    assert deliver(till) == ["quarantined"]
    [stuck] = shifts(shop)
    adm = shop["w"].admin()
    assert seen(shop, adm) == {stuck.id: False}             # the centre cannot know yet that the old till is gone
    revoke(shop, old)
    adm = shop["w"].admin()
    assert seen(shop, adm) == {stuck.id: True}
    assert len(z_blockers(shop, adm)) == 1
    r = office_close(adm, stuck.id, 5_200, f"  {NOTE} ")
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["status"], out["expected_cents"], out["counted_cents"], out["variance_cents"], out["note"],
            out["closed_by_name"], out["stranded"]) == ("closed", 5_250, 5_200, -50, NOTE, "Omanik", False)
    assert z_blockers(shop, adm) == []
    [event] = central(shop, AuthEvent, AuthEvent.event == "drawer.closed_in_office")
    assert (event.tenant_id, event.outcome, event.staff_id) == ("t-a", "ok", shifts(shop)[0].closed_by)
    assert all(x in event.detail for x in ("52,50", "52,00", "0,50"))
    assert office_close(adm, stuck.id, 5_250).status_code == 409                       # once only
    assert retry(shop, "drawer_open")["status"] == "resolved"
    assert again.sell(shop["reg"]).status_code == 201
    assert deliver(till) == ["quarantined", "acked"]
    assert waiting(shop) == []
    assert [(d.status, d.opening_float_cents, d.cash_sales_cents, d.sale_count, d.variance_cents) for d in shifts(shop)] \
        == [("closed", 5_000, 250, 1, -50), ("open", 7_000, 250, 1, None)]


@pytest.mark.parametrize("case", ["the till works", "opened at the centre", "another device is revoked"])
def test_a_working_tills_shift_is_never_closed_in_office(shop, till, make_till, case):  # noqa: F811
    if case == "opened at the centre":
        open_drawer(shop["till"], shop["reg"], 1_000)
    else:
        assert till.enroll(code_for(shop)).status_code == 201
        open_drawer(till.unlock(KATI), shop["reg"], 1_000)
        assert deliver(till) == ["acked"]
    if case == "another device is revoked":                 # its own opening waits, so it opened nothing here
        other = make_till("other")
        other.enroll(code_for(shop))
        open_drawer(other.unlock(KATI), shop["reg"], 2_000)
        assert deliver(other) == ["quarantined"]
        revoke(shop, other.settings.edge_device_id)
    [d] = shifts(shop)
    adm = shop["w"].admin()
    assert seen(shop, adm) == {d.id: False}
    r = office_close(adm, d.id, 1_000)
    assert (r.status_code, r.json()["error"]) == (409, "shift_has_till")
    assert [x.status for x in shifts(shop)] == ["open"]
    assert central(shop, AuthEvent, AuthEvent.event == "drawer.closed_in_office") == []


def test_only_a_manager_of_the_place_closes_it_with_a_count_and_a_reason(shop, till, kati):  # noqa: F811
    w = shop["w"]
    open_drawer(kati, shop["reg"], 1_000)
    deliver(till)
    revoke(shop, till.settings.edge_device_id)
    [d] = shifts(shop)
    assert office_close(shop["till"], d.id, 1_000).status_code in (401, 403)           # a till session is not OFFICE
    assert w.c.post(f"/api/v1/admin/drawers/{d.id}/close", json={"counted_cents": 1_000, "note": NOTE}).status_code == 401
    assert office_close(w.admin("t-b"), d.id, 1_000).status_code == 404                # another company
    adm = w.admin()
    for cents, note in ((-1, NOTE), ("1000", NOTE), (10.5, NOTE), (None, NOTE), (1_000, "    "), (1_000, "x       "),
                        (1_000, None)):
        assert office_close(adm, d.id, cents, note).status_code in (400, 422), (cents, note)
    assert [x.status for x in shifts(shop)] == ["open"]
    assert office_close(adm, d.id, 1_000).status_code == 200


def test_a_manager_of_another_place_may_not(shop, till, kati):  # noqa: F811
    from test_auth import MGR_PW
    w = shop["w"]
    open_drawer(kati, shop["reg"], 1_000)
    deliver(till)
    revoke(shop, till.settings.edge_device_id)
    [d] = shifts(shop)
    clients = {}
    for loc in ("L1", "L2"):
        adm = w.admin()
        sid = w.staff(adm, f"Juhataja {loc}", [("manager", w.ids[("t-a", loc)])], None)
        r = adm.put(f"/api/v1/admin/staff/{sid}/credentials", {"login": f"juhataja-{loc.lower()}", "password": MGR_PW})
        assert r.status_code == 200, r.text
        clients[loc] = w.admin("t-a", login=f"juhataja-{loc.lower()}", password=MGR_PW, secret=r.json()["totp_secret"])
    assert office_close(clients["L2"], d.id, 1_000).status_code == 403
    assert [x.status for x in shifts(shop)] == ["open"]
    assert office_close(clients["L1"], d.id, 1_000).status_code == 200


def test_nothing_more_is_taken_from_a_revoked_till(shop, till, kati):  # noqa: F811
    """Why the waiting entries come first: afterwards nobody can accept them."""
    device = till.settings.edge_device_id
    with shop["w"].app.state.session_factory.begin() as s:
        s.get(Device, device).last_seen_at = None
    open_drawer(shop["till"], shop["reg"], 900)             # another float: the till's opening waits
    open_drawer(kati, shop["reg"], 1_000)
    assert deliver(till) == ["quarantined"]
    revoke(shop, device)
    assert "revoked" in retry(shop, "drawer_open", 409)["message"]
    assert [x.status for x in central(shop, DeviceInbox)] == ["quarantined"]
