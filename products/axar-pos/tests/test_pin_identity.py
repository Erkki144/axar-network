"""#81 PIN is the identity, the device is the register (owner P0, 27.11.2026).

Real sessions only (no demo identity). Every merge-blocking case from the
issue has a test here: one input (the PIN) opens the device's own register;
the client never names the staff member or the register; two active staff
of one tenant never share a PIN (the database decides, also under
concurrency); tenants are isolated; wrong / unknown / not-granted PINs look
the same and count against the device; register grants are checked at login
AND on every request; the PIN is never stored in clear or written to audit.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import UUID

from axar_pos import auth

from sqlalchemy import func, select
from test_auth import TEST_KEY, Client, open_drawer, settings, shop, world  # noqa: F401  (fixtures)

from axar_pos.models import AuthEvent, AuthSession, Sale, Staff

PIN_ONLY = "/api/v1/auth/pin-login"


def pin_only(w, device_token, pin):
    return w.c.post(PIN_ONLY, json={"pin": pin}, headers={"X-Device-Token": device_token})


def session_count(w):
    with w.app.state.session_factory() as s:
        return s.scalar(select(func.count()).select_from(AuthSession))


# ------------------------------------------------------------ the journey


def test_pin_alone_opens_the_devices_own_register(shop):
    w = shop["w"]
    r = pin_only(w, shop["dev"], "4829")
    assert r.status_code == 200, r.text
    me = Client(w.c, r.json()["token"], shop["dev"]).get("/api/v1/auth/me").json()
    assert me["staff_id"] == shop["cashier"] and me["register_id"] == shop["reg"] and me["kind"] == "till"
    # A different person's PIN on the same device opens the same register as them.
    r = pin_only(w, shop["dev"], "7351")
    assert r.status_code == 200
    me = Client(w.c, r.json()["token"], shop["dev"]).get("/api/v1/auth/me").json()
    assert me["staff_id"] == shop["manager"] and me["register_id"] == shop["reg"]


def test_client_cannot_name_the_register_or_override_identity(shop):
    w = shop["w"]
    other_reg = w.ids[("t-a", "L1", "R2")]
    for extra in ({"register_id": other_reg}, {"tenant_id": "t-b"}, {"role": "owner"}):
        r = w.c.post(PIN_ONLY, json={"pin": "4829", **extra}, headers={"X-Device-Token": shop["dev"]})
        assert r.status_code == 422, (extra, r.text)
    # Any client-named staff_id is refused before the PIN is even checked (the PIN decides).
    for who in (shop["manager"], shop["cashier"]):
        r = w.c.post(PIN_ONLY, json={"pin": "4829", "staff_id": who}, headers={"X-Device-Token": shop["dev"]})
        assert r.status_code == 403 and r.json()["error"] == "pin_only_mode"
    # No device token: no login at all.
    assert w.c.post(PIN_ONLY, json={"pin": "4829"}).status_code in (401, 403)


def test_wrong_unknown_and_not_granted_pins_look_identical_and_lock_the_device(shop, monkeypatch):
    w, adm = shop["w"], shop["adm"]
    # Someone whose PIN is right but who may not work on this register.
    # Real identifier can contain the same digits as a PIN. Force this case.
    collision = UUID("61520000-0000-4000-8000-000000000001")
    with monkeypatch.context() as m:
        m.setattr(auth, "uuid", SimpleNamespace(uuid4=lambda: collision))
        other = w.staff(adm, "Liis", [("cashier", w.ids[("t-a", "L2")])], "6152")
    assert other == str(collision)
    before = session_count(w)
    bodies = set()
    for pin in ("1111", "0000", "6152", "abcd", "12"):  # LOCK_AFTER = 5
        r = pin_only(w, shop["dev"], pin)
        assert r.status_code == 401, (pin, r.text)
        bodies.add(r.text)
    assert len(bodies) == 1, bodies  # no oracle: one generic answer
    # 5 failures: the DEVICE is locked (durable, in the database), even for a correct PIN.
    assert pin_only(w, shop["dev"], "4829").status_code == 429
    assert session_count(w) == before
    with w.app.state.session_factory() as s:
        events = list(s.scalars(select(AuthEvent).order_by(AuthEvent.id)))
        staff_ids = set(s.scalars(select(Staff.id)))
        # Check structured identity fields against their actual source, not a
        # substring of a random UUID. Only known identifier fields in details
        # are normalized; raw credentials in any other text still fail.
        assert all(e.staff_id is None or e.staff_id in staff_ids for e in events)
        details = []
        for e in events:
            detail = e.detail or ""
            for sid in staff_ids:
                for key in ("new", "target"):
                    detail = detail.replace(f"{key}={sid}", f"{key}=<staff-id>")
            details.append(detail)
        pin_events = [e for e in events if e.event == "login.pin" and e.outcome in ("fail", "locked")]
        assert [e.detail for e in pin_events] == [
            "mode=pin_only reason=no_match", "mode=pin_only reason=no_match",
            "mode=pin_only reason=not_granted", "mode=pin_only reason=no_match",
            "mode=pin_only reason=no_match", "mode=pin_only",
        ]
        not_granted = s.scalar(select(func.count()).select_from(AuthEvent).where(
            AuthEvent.detail == "mode=pin_only reason=not_granted", AuthEvent.staff_id == other))
        st = s.get(Staff, shop["cashier"])
    assert not any(p in d for d in details for p in ("4829", "6152", "1111", "7351"))  # never the PIN
    assert not_granted == 1  # the office can see who tried where
    assert st.pin_index == auth.pin_index(auth.pin_pepper(TEST_KEY), st.tenant_id, "4829")
    assert st.pin_hash.startswith("$argon2id$") and auth.verify_secret(st.pin_hash, "4829")
    assert st.pin_hash != "4829"


# ------------------------------------------------------ uniqueness / tenants


def test_two_active_staff_cannot_share_a_pin_but_tenants_can(shop):
    w, adm = shop["w"], shop["adm"]
    loc = shop["loc"]
    r = adm.post("/api/v1/admin/staff", {"display_name": "Teine", "pin": "4829",
                                         "roles": [{"role": "cashier", "location_id": loc}]})
    assert r.status_code == 409 and r.json()["error"] == "pin_unavailable", r.text
    assert "Kati" not in r.text  # never says whose PIN it is
    newbie = w.staff(adm, "Teine", [("cashier", loc)], "5937")
    r = adm.put(f"/api/v1/admin/staff/{newbie}/pin", {"pin": "4829"})
    assert r.status_code == 409 and r.json()["error"] == "pin_unavailable"
    # Tenant B may use the same digits; each device finds only its own tenant's person.
    adm_b = w.admin("t-b")
    loc_b = w.ids[("t-b", "L1")]
    b_staff = w.staff(adm_b, "Bee", [("cashier", loc_b)], "4829")
    dev_b = w.device(adm_b, tenant="t-b", loc="L1", reg="R1")
    r = pin_only(w, dev_b, "4829")
    assert r.status_code == 200
    me = Client(w.c, r.json()["token"], dev_b).get("/api/v1/auth/me").json()
    assert me["staff_id"] == b_staff and me["tenant_id"] == "t-b"
    # A tenant-B-only PIN gives nothing on a tenant-A device.
    w.staff(adm_b, "Bee2", [("cashier", loc_b)], "3816")
    assert pin_only(w, shop["dev"], "3816").status_code == 401


def test_concurrent_assignment_of_one_pin_has_exactly_one_winner(shop):
    w, adm = shop["w"], shop["adm"]
    loc = shop["loc"]
    a = w.staff(adm, "Ann", [("cashier", loc)], "2846")
    b = w.staff(adm, "Ben", [("cashier", loc)], "3957")

    def put(staff_id):
        return adm.put(f"/api/v1/admin/staff/{staff_id}/pin", {"pin": "6284"}).status_code

    with ThreadPoolExecutor(2) as pool:
        codes = sorted(pool.map(put, [a, b]))
    assert codes == [204, 409], codes
    with w.app.state.session_factory() as s:
        from axar_pos.db import bind_tenant

        bind_tenant(s, "t-a")
        holders = s.scalars(select(Staff.pin_index).where(Staff.tenant_id == "t-a",
                                                         Staff.pin_index.is_not(None))).all()
    assert len(holders) == len(set(holders))
    winner = Client(w.c, pin_only(w, shop["dev"], "6284").json()["token"], shop["dev"]).get("/api/v1/auth/me")
    assert winner.json()["staff_id"] in (a, b)


def test_server_generated_pin_is_unique_and_shown_once(shop):
    w, adm = shop["w"], shop["adm"]
    r = adm.post("/api/v1/admin/staff", {"display_name": "Uus", "roles": [{"role": "cashier",
                                                                            "location_id": shop["loc"]}]})
    st = r.json()["id"]
    r = adm.post(f"/api/v1/admin/staff/{st}/pin/generate")
    assert r.status_code == 200, r.text
    pin = r.json()["pin"]
    assert pin.isascii() and pin.isdigit() and len(pin) == 4
    assert pin_only(w, shop["dev"], pin).status_code == 401            # no till granted yet (explicit)
    assert adm.put(f"/api/v1/admin/staff/{st}/registers", {"register_ids": [shop["reg"]]}).status_code == 200
    r = pin_only(w, shop["dev"], pin)
    assert r.status_code == 200
    staff = {x["id"]: x for x in adm.get("/api/v1/admin/staff").json()}
    assert staff[st]["pin_indexed"] is True and "pin" not in staff[st]


# ------------------------------------------------------------ grants


def test_register_grant_is_checked_at_login_and_on_every_request(shop):
    w, adm, till = shop["w"], shop["adm"], shop["till"]
    r1, r2 = shop["reg"], w.ids[("t-a", "L1", "R2")]
    assert till.get("/api/v1/auth/me").status_code == 200
    r = adm.put(f"/api/v1/admin/staff/{shop['cashier']}/registers", {"register_ids": [r2]})
    assert r.status_code == 200 and r.json()["register_ids"] == [r2], r.text
    # The open session on R1 ends at the very next request.
    assert till.get("/api/v1/auth/me").status_code == 401
    r = till.post("/api/v1/sales/cash", {"register_id": r1, "tendered_cents": 1000, "lines": []},
                  {"Idempotency-Key": "k-after-revoke"})
    assert r.status_code == 401
    with w.app.state.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(Sale)) == 0
        assert s.scalar(select(func.count()).select_from(AuthEvent).where(
            AuthEvent.event == "session.revoked", AuthEvent.outcome == "grant")) == 1
    # R1 refuses the PIN; the R2 device accepts it and opens R2.
    assert pin_only(w, shop["dev"], "4829").status_code == 401
    dev2 = w.device(adm, reg="R2", name="Kassa 2")
    r = pin_only(w, dev2, "4829")
    assert r.status_code == 200
    assert Client(w.c, r.json()["token"], dev2).get("/api/v1/auth/me").json()["register_id"] == r2
    # Empty list = NO till (never "all"): the R2 session ends too.
    till2 = Client(w.c, r.json()["token"], dev2)
    assert adm.put(f"/api/v1/admin/staff/{shop['cashier']}/registers", {"register_ids": []}).status_code == 200
    assert till2.get("/api/v1/auth/me").status_code == 401
    assert pin_only(w, shop["dev"], "4829").status_code == 401 and pin_only(w, dev2, "4829").status_code == 401


def test_grant_needs_a_role_there_and_stays_in_the_tenant(shop):
    w, adm = shop["w"], shop["adm"]
    url = f"/api/v1/admin/staff/{shop['cashier']}/registers"
    r = adm.put(url, {"register_ids": [w.ids[("t-a", "L2", "R1")]]})
    assert r.status_code == 422 and r.json()["error"] == "invalid_grant"
    assert adm.put(url, {"register_ids": [w.ids[("t-b", "L1", "R1")]]}).status_code == 404
    assert adm.put(url, {"register_ids": [999999]}).status_code == 404
    assert adm.put(url, {"register_ids": ["1"]}).status_code == 422
    # A till token never reaches grant management (#76 realms).
    r = shop["till"].put(url, {"register_ids": []})
    assert r.status_code == 403 and r.json()["error"] == "wrong_realm"


def test_role_removal_or_deactivation_ends_the_open_session_and_frees_the_pin(shop):
    w, adm, till = shop["w"], shop["adm"], shop["till"]
    r = adm.post(f"/api/v1/admin/staff/{shop['cashier']}/deactivate")
    assert r.status_code in (200, 204), r.text
    assert till.get("/api/v1/auth/me").status_code == 401
    assert pin_only(w, shop["dev"], "4829").status_code == 401
    # The PIN of a deactivated person can be given to a new colleague.
    w.staff(adm, "Järglane", [("cashier", shop["loc"])], "4829")
    assert pin_only(w, shop["dev"], "4829").status_code == 200


# ----------------------------------------------------- legacy migration


def test_legacy_pin_cannot_bypass_pin_only_mode_and_gets_a_new_pin_in_office(shop):
    """AION 05.12: the pre-#81 name-grid path (client-named staff_id) is closed
    whenever PIN identity is configured, also for a legacy PIN without an
    index. The office flags such people and issues a new PIN."""
    w, adm = shop["w"], shop["adm"]
    with w.app.state.session_factory() as s:
        from axar_pos.db import bind_tenant

        bind_tenant(s, "t-a")
        st = s.get(Staff, shop["manager"])
        st.pin_index = None  # as before migration 0011
        s.commit()
    assert pin_only(w, shop["dev"], "7351").status_code == 401  # not findable
    staff = {x["id"]: x for x in adm.get("/api/v1/admin/staff").json()}
    assert staff[shop["manager"]]["pin_indexed"] is False  # the office sees who needs a new PIN
    before = session_count(w)
    r = w.c.post(PIN_ONLY, json={"staff_id": shop["manager"], "pin": "7351"}, headers={"X-Device-Token": shop["dev"]})
    assert r.status_code == 403 and r.json()["error"] == "pin_only_mode"
    assert session_count(w) == before                          # no session, no backfill
    new = adm.post(f"/api/v1/admin/staff/{shop['manager']}/pin/generate").json()["pin"]
    assert pin_only(w, shop["dev"], new).status_code == 200

def test_step_up_approval_and_money_still_work_after_pin_only_login(shop):
    """Manager step-up for refunds / cash-out is unchanged (owner: keep it)."""
    w = shop["w"]
    till = Client(w.c, pin_only(w, shop["dev"], "4829").json()["token"], shop["dev"])
    open_drawer(till, shop["reg"])
    sale = till.sell(shop["reg"])
    assert sale.status_code == 201, sale.text
    r = till.post("/api/v1/sales/{}/refunds".format(sale.json()["id"]),
                  {"register_id": shop["reg"], "lines": [{"line_no": 1, "quantity": 1}], "reason": "vale toode"},
                  {"Idempotency-Key": "refund-without-manager"})
    assert r.status_code in (403, 428), r.text  # needs the manager's own PIN as a step-up


def test_locked_till_screen_gets_no_list_of_cashiers(shop):
    """#81: the PIN screen shows no names, not even the approving managers."""
    info = shop["w"].c.get("/api/v1/auth/device", headers={"X-Device-Token": shop["dev"]}).json()
    assert info["pin_only"] is True
    assert info["staff"] == []          # no names at all: the approving manager also types only a PIN


def test_office_lists_registers_for_grants_and_the_till_cannot(shop):
    regs = shop["adm"].get("/api/v1/admin/registers").json()
    assert {r["id"] for r in regs} >= {shop["reg"]} and all(r["location"]["id"] for r in regs)
    assert all(not r["code"].startswith("L1") or r["location"]["id"] == shop["loc"] for r in regs)
    r = shop["till"].get("/api/v1/admin/registers")
    assert r.status_code == 403 and r.json()["error"] == "wrong_realm"


def test_receipt_shows_the_cashiers_name_not_the_internal_id(shop):
    till = shop["till"]
    open_drawer(till, shop["reg"])
    sale = till.sell(shop["reg"])
    assert sale.status_code == 201, sale.text
    text = till.get(f"/api/v1/sales/{sale.json()['id']}/receipt.txt").text
    assert "Kassiir Kati" in text
    assert shop["cashier"] not in text            # the staff ID stays on the sale, not on paper
    assert sale.json()["cashier_id"] == shop["cashier"]



def test_manager_step_up_by_pin_alone_and_it_is_no_pin_oracle(shop):
    """#81: the approving manager types only their PIN. The requester's own
    PIN, a non-manager colleague's PIN and an unknown PIN all give the same
    401, count against the device and create no approval."""
    w, till = shop["w"], shop["till"]
    open_drawer(till, shop["reg"])
    sale = till.sell(shop["reg"]).json()
    req = {"sale_id": sale["id"], "register_id": shop["reg"], "lines": [{"line_no": 1, "quantity": 1}],
           "reason": "klient tagastas"}
    bodies = set()
    for pin in ("4829", "9164", "1357"):          # own PIN, the cook's PIN, nobody's PIN
        r = till.post("/api/v1/auth/approvals", {"action": "refund", "pin": pin, "request": req})
        assert r.status_code == 401, (pin, r.text)
        bodies.add(r.text)
    assert len(bodies) == 1
    with w.app.state.session_factory() as s:
        from axar_pos.db import bind_tenant
        from axar_pos.models import Approval, Device

        bind_tenant(s, "t-a")
        assert s.scalar(select(func.count()).select_from(Approval)) == 0
        assert s.scalar(select(Device.failed_pin_attempts)) == 3
    r = till.post("/api/v1/auth/approvals", {"action": "refund", "pin": "7351", "request": req})
    assert r.status_code == 201, r.text
    assert r.json()["approver_role"] == "manager"
    done = till.post(f"/api/v1/sales/{sale['id']}/refunds",
                     {k: v for k, v in req.items() if k != "sale_id"},
                     {"Idempotency-Key": "refund-pin-only", "X-Approval-Id": r.json()["approval_id"]})
    assert done.status_code == 201, done.text
    with w.app.state.session_factory() as s:
        from axar_pos.models import Refund

        bind_tenant(s, "t-a")
        assert s.scalar(select(Refund.approved_by)) == shop["manager"]



# ------------------------------------------------ AION 05.12: fail-closed grants


def test_no_grants_means_no_till_even_with_a_role_there(shop):
    w, adm = shop["w"], shop["adm"]
    sid = w.staff(adm, "Ilma kassata", [("cashier", shop["loc"])], "5173", grant=False)
    assert pin_only(w, shop["dev"], "5173").status_code == 401
    staff = {x["id"]: x for x in adm.get("/api/v1/admin/staff").json()}
    assert staff[sid]["register_ids"] == []


def test_last_grant_removed_revokes_the_open_session_on_its_next_request(shop):
    w, adm, till = shop["w"], shop["adm"], shop["till"]
    assert till.get("/api/v1/auth/me").status_code == 200
    assert adm.put(f"/api/v1/admin/staff/{shop['cashier']}/registers", {"register_ids": []}).status_code == 200
    r = till.post("/api/v1/drawer/open", {"register_id": shop["reg"], "opening_float_cents": 0})
    assert r.status_code == 401
    with w.app.state.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(AuthEvent).where(
            AuthEvent.event == "session.revoked", AuthEvent.outcome == "grant")) == 1


def test_unbound_device_sells_nothing(shop):
    w, adm = shop["w"], shop["adm"]
    unbound = w.device(adm, reg=None, name="Sidumata")
    assert pin_only(w, unbound, "4829").status_code == 401


def test_new_register_is_not_granted_implicitly(shop):
    w, adm = shop["w"], shop["adm"]
    from axar_pos.models import Register

    with w.app.state.session_factory() as s:
        from axar_pos.db import bind_tenant

        bind_tenant(s, "t-a")
        s.add(Register(tenant_id="t-a", location_id=shop["loc"], code="L1R9", name="Uus kassa"))
        s.commit()
    w.ids[("t-a", "L1", "R9")] = next(x["id"] for x in adm.get("/api/v1/admin/registers").json()
                                      if x["code"] == "L1R9")
    dev9 = w.device(adm, reg="R9", name="Uus")
    assert pin_only(w, dev9, "4829").status_code == 401        # same location, role there, no grant
    assert adm.put(f"/api/v1/admin/staff/{shop['cashier']}/registers",
                   {"register_ids": [shop["reg"], w.ids[("t-a", "L1", "R9")]]}).status_code == 200
    assert pin_only(w, dev9, "4829").status_code == 200


def test_inactive_register_refuses_login_open_sessions_and_new_grants(shop):
    w, adm, till = shop["w"], shop["adm"], shop["till"]
    from axar_pos.models import Register

    with w.app.state.session_factory() as s:
        from axar_pos.db import bind_tenant

        bind_tenant(s, "t-a")
        s.get(Register, shop["reg"]).active = False
        s.commit()
    assert till.get("/api/v1/auth/me").status_code == 401           # open session ends
    assert pin_only(w, shop["dev"], "4829").status_code == 401
    r = adm.put(f"/api/v1/admin/staff/{shop['manager']}/registers", {"register_ids": [shop["reg"]]})
    assert r.status_code == 422 and r.json()["error"] == "invalid_grant"


def test_grant_for_another_location_or_tenant_never_opens_this_till(shop):
    w, adm = shop["w"], shop["adm"]
    # A person granted only on L1 cannot use an L2 device, and another tenant's PIN finds nobody here.
    dev_l2 = w.device(adm, loc="L2", reg="R1", name="L2 kassa")
    assert pin_only(w, dev_l2, "4829").status_code == 401
    adm_b = w.admin("t-b")
    w.staff(adm_b, "B", [("cashier", w.ids[("t-b", "L1")])], "6391")
    assert pin_only(w, shop["dev"], "6391").status_code == 401


def test_new_pins_are_four_ascii_digits_legacy_still_works_until_reset(shop):
    w, adm = shop["w"], shop["adm"]
    role = [{"role": "cashier", "location_id": shop["loc"]}]
    url = "/api/v1/admin/staff"
    for wrong in ("582913", "58291", "58291378", "５８２９", "582", "0000", "1234"):
        assert adm.post(url, {"display_name": "Invalid", "roles": role, "pin": wrong}).status_code == 422
        assert adm.put(f"{url}/{shop['cashier']}/pin", {"pin": wrong}).status_code == 422
    # Failed policy changes did not rewrite the current credential.
    assert pin_only(w, shop["dev"], "4829").status_code == 200
    # Simulate a pre-policy credential, not an actual company's record.
    with w.app.state.session_factory.begin() as s:
        st = s.get(Staff, shop["cashier"])
        auth._assign_pin(st, "582913", auth.pin_pepper(TEST_KEY))
    assert pin_only(w, shop["dev"], "582913").status_code == 200
    r = adm.put(f"{url}/{shop['cashier']}/pin", {"pin": "0582"})
    assert r.status_code == 204
    assert pin_only(w, shop["dev"], "582913").status_code == 401
    assert pin_only(w, shop["dev"], "0582").status_code == 200
