"""#81 / #252 p2: a till's shift reaches the centre with its sales; nobody opens a drawer there by hand.

Two real nodes with real identity (``test_edge_setup.Till``). Every expected sum is written out here,
not read back from the till. Forged entries go in through the public push endpoint."""

import json
from datetime import timedelta

import pytest
from sqlalchemy import select
from test_auth import open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_edge_login import KATI
from test_edge_setup import central, code_for, lose_the_database, make_till, till  # noqa: F401 - fixtures
from test_offline_device_binding import _push, _wire

from axar_pos import edge_sync, journal, reconcile
from axar_pos.models import (DeviceInbox, DeviceJournalEntry, DrawerCashMovement, DrawerSession, OutboxEvent, Product,
                             Refund, Sale, SyncOutbox)

MART = "7351"


@pytest.fixture
def kati(shop, till):
    assert till.enroll(code_for(shop)).status_code == 201
    return till.unlock(KATI)


def deliver(till):
    r = edge_sync.Runner(till.app.state.request_factory, till.settings).round()
    assert r.state == "idle", r
    return [x.status for x in till.rows(SyncOutbox)]


def waiting(shop):
    return [(x.entry_type, x.reason.split(":")[0]) for x in central(shop, DeviceInbox, DeviceInbox.status == "quarantined")]


def approve(kati, action, request, pin=MART):
    r = kati.post("/api/v1/auth/approvals", {"action": action, "pin": pin, "request": request})
    assert r.status_code == 201, r.text
    return {"X-Approval-Id": r.json()["approval_id"]}


def move(cl, drawer, direction, cents, headers=None, key="move-0001"):
    return cl.post(f"/api/v1/drawer/{drawer}/movements", {
        "direction": direction, "amount_cents": cents, "reason_code": "OTHER", "reason_text": "vahetusraha"},
        {"Idempotency-Key": key, **(headers or {})})


def close(cl, drawer, cents, headers=None, note=None):
    return cl.post(f"/api/v1/drawer/{drawer}/close", {"counted_cents": cents, "note": note}, headers)


def set_price(shop, cents):
    with shop["w"].app.state.session_factory.begin() as s:
        s.scalar(select(Product).where(Product.tenant_id == "t-a", Product.sku == "KOHV")).price_cents = cents


def retry(shop, entry_type, status=200):
    row = next(x for x in central(shop, DeviceInbox, DeviceInbox.status == "quarantined") if x.entry_type == entry_type)
    r = shop["w"].admin().post(f"/api/v1/sync/quarantine/{row.id}/retry")
    assert r.status_code == status, r.text
    return r.json()


def r13(shop):
    with shop["w"].app.state.session_factory() as s:
        return reconcile._sync_inbox(s, "t-a").out()


# ------------------------------------------------------------- the whole shift


def test_a_whole_offline_shift_is_the_same_at_the_centre(shop, till, kati):
    w = shop["w"]
    till.up = False
    opened = w.clock()
    d = open_drawer(kati, shop["reg"], 10_000)["id"]
    w.clock.at += timedelta(minutes=5)
    sale = kati.sell(shop["reg"], qty=3)                                    # 7,50
    assert sale.status_code == 201, sale.text
    assert move(kati, d, "in", 2_000).status_code == 201
    refused = move(kati, d, "out", 5_000, key="move-0002")
    assert refused.status_code == 403, refused.text
    till.up = True
    till.unlock(MART)                                                       # the manager was at this till once online
    kati = till.unlock(KATI)
    till.up = False
    out = {"drawer_id": d, "direction": "out", "amount_cents": 5_000, "reason_code": "OTHER", "reason_text": "vahetusraha"}
    assert move(kati, d, "out", 5_000, approve(kati, "drawer_cash_out", out), "move-0002").status_code == 201
    w.clock.at += timedelta(minutes=5)
    counted = {"drawer_id": d, "counted_cents": 7_700}                      # 100 + 7,50 + 20 - 50 = 77,50; 0,50 short
    assert close(kati, d, 7_700, approve(kati, "drawer_close", counted), "Puudu 50 senti").status_code == 200
    closed = w.clock()
    w.clock.at += timedelta(hours=2)
    till.up = True
    assert deliver(till) == ["acked"] * 5

    [c] = central(shop, DrawerSession)
    assert (c.register_id, c.status, c.opened_by, c.opened_at, c.closed_by, c.closed_at) == \
        (shop["reg"], "closed", shop["cashier"], opened, shop["cashier"], closed)
    assert (c.opening_float_cents, c.cash_sales_cents, c.sale_count, c.cash_in_cents, c.cash_out_cents) == \
        (10_000, 750, 1, 2_000, 5_000)
    assert (c.expected_cents, c.counted_cents, c.variance_cents, c.note) == (7_750, 7_700, -50, "Puudu 50 senti")
    assert [(m.direction, m.amount_cents, m.actor) for m in central(shop, DrawerCashMovement)] == \
        [("in", 2_000, shop["cashier"]), ("out", 5_000, shop["cashier"])]
    [s] = central(shop, Sale)
    assert (s.drawer_session_id, s.total_cents) == (c.id, 750)
    assert sorted(e.type for e in central(shop, OutboxEvent) if e.type.startswith("drawer.")) == \
        ["drawer.cash.moved", "drawer.cash.moved", "drawer.closed", "drawer.opened"]
    found = r13(shop)
    assert (found["checked"], found["status"]) == (5, "ok"), found
    with till.f() as s:
        assert journal.verify(s, "t-a", f"device:{till.settings.edge_device_id}")["problems"] == []


def test_two_days_need_nobody_at_the_centre_and_the_first_day_gets_its_z(shop, till, kati):
    w = shop["w"]
    day = w.clock().date().isoformat()
    for cents in (250, 500):
        d = open_drawer(kati, shop["reg"], 1_000)["id"]
        assert kati.sell(shop["reg"], qty=cents // 250).status_code == 201
        assert close(kati, d, 1_000 + cents).status_code == 200
        assert set(deliver(till)) == {"acked"}
        w.clock.at += timedelta(days=1)
        kati = till.unlock(KATI)
    assert [(d.expected_cents, d.variance_cents) for d in central(shop, DrawerSession)] == [(1_250, 0), (1_500, 0)]
    r = w.admin().post("/api/v1/admin/day-closures", {"location_id": shop["loc"], "business_date": day})
    assert r.status_code == 201, r.text
    assert (r.json()["report"]["gross_cents"], r.json()["report"]["expected_cash_cents"]) == (250, 1_250)


def test_a_lost_answer_opens_and_closes_once(shop, till, kati):
    d = open_drawer(kati, shop["reg"], 1_000)["id"]
    move(kati, d, "in", 300)
    close(kati, d, 1_300)

    def lose():
        raise TimeoutError("answer lost")
    till.after = lose
    assert edge_sync.Runner(till.app.state.request_factory, till.settings).round().state == "retry"
    till.after = lambda: None
    shop["w"].clock.at += timedelta(minutes=10)
    assert deliver(till) == ["acked"] * 3
    [c] = central(shop, DrawerSession)
    assert (c.status, c.cash_in_cents, c.expected_cents) == ("closed", 300, 1_300)
    assert len(central(shop, DrawerCashMovement)) == 1


def test_a_refused_operation_leaves_no_entry(shop, till, kati):
    """Journal and drawer change together or not at all."""
    d = open_drawer(kati, shop["reg"], 1_000)["id"]
    again = kati.post("/api/v1/drawer/open", {"register_id": shop["reg"], "opening_float_cents": 1_000})
    assert again.status_code == 409
    assert close(kati, d, 900).status_code == 403                           # short, no manager
    assert move(kati, d, "in", 100).status_code == move(kati, d, "in", 100).status_code == 201     # same key twice
    assert [x.entry_type for x in till.rows(DeviceJournalEntry)] == ["drawer_open", "cash_move"]


def test_a_change_of_the_drawer_after_the_entry_is_noticed(shop, till, kati):
    d = open_drawer(kati, shop["reg"], 1_000)["id"]
    close(kati, d, 1_000)
    with till.f.begin() as s:
        s.get(DrawerSession, d).counted_cents = 5
    with till.f() as s:
        assert "drawer_close" in str(journal.verify(s, "t-a", f"device:{till.settings.edge_device_id}")["problems"])


# ------------------------------------------------- a drawer is open at the centre


def test_the_same_opening_made_by_hand_at_the_centre_is_joined(shop, till, kati):
    by_hand = open_drawer(shop["till"], shop["reg"], 1_000)["id"]
    d = open_drawer(kati, shop["reg"], 1_000)["id"]
    kati.sell(shop["reg"])
    close(kati, d, 1_250)
    assert deliver(till) == ["acked"] * 3
    [c] = central(shop, DrawerSession)
    assert (c.id, c.status, c.expected_cents, c.variance_cents) == (by_hand, "closed", 1_250, 0)


@pytest.mark.parametrize("case", ["other float", "used", "another till's"])
def test_any_other_open_drawer_makes_the_opening_wait(shop, till, make_till, case):
    if case == "another till's":
        old = make_till("old")
        assert old.enroll(code_for(shop)).status_code == 201
        open_drawer(old.unlock(KATI), shop["reg"], 1_000)
        assert deliver(old) == ["acked"]
    else:
        open_drawer(shop["till"], shop["reg"], 1_000 if case == "used" else 900)
        if case == "used":
            assert shop["till"].sell(shop["reg"]).status_code == 201
    till.enroll(code_for(shop))
    kati = till.unlock(KATI)
    d = open_drawer(kati, shop["reg"], 1_000)["id"]
    close(kati, d, 1_000)
    assert deliver(till) == ["quarantined"] * 2
    assert waiting(shop) == [("drawer_open", "drawer_already_open"), ("drawer_close", "shift_not_opened")]
    assert "drawer_already_open" in retry(shop, "drawer_open", 409)["message"]
    [c] = central(shop, DrawerSession)
    assert c.status == "open"
    assert close(shop["till"], c.id, {"used": 1_250, "other float": 900}.get(case, 1_000)).status_code == 200
    assert retry(shop, "drawer_open")["status"] == "resolved"
    assert retry(shop, "drawer_close")["status"] == "resolved"
    assert [(x.status, x.expected_cents, x.variance_cents) for x in central(shop, DrawerSession)][1:] == [("closed", 1_000, 0)]


# ---------------------------------------------------------- money still in doubt


def test_a_shift_closes_although_one_of_its_sales_waits_and_says_so(shop, till, kati):
    """The till has 2,50 more than the centre can account for. It is neither hidden nor blocks tomorrow."""
    d = open_drawer(kati, shop["reg"], 1_000)["id"]
    kati.sell(shop["reg"])
    set_price(shop, 300)                                                    # as if the centre always had 3,00
    kati.sell(shop["reg"])
    close(kati, d, 1_500)
    assert deliver(till) == ["acked", "quarantined", "quarantined", "acked"]
    [c] = central(shop, DrawerSession)
    assert (c.status, c.expected_cents, c.counted_cents, c.variance_cents) == ("closed", 1_000, 1_500, 500)
    assert c.note == ("Kassa järgi pidi sahtlis olema 15,00 €, keskserveri järgi 10,00 €. "
                      "Vaata kontoris „Ootel kassakirjed“.")
    d = open_drawer(kati, shop["reg"], 0)["id"]
    assert deliver(till)[-1] == "acked"


def test_a_dismissed_cash_movement_stays_visible(shop, till, make_till, kati):
    open_drawer(shop["till"], shop["reg"], 1)                               # so the till's opening waits
    d = open_drawer(kati, shop["reg"], 1_000)["id"]
    move(kati, d, "in", 700)
    assert deliver(till) == ["quarantined"] * 2
    adm = shop["w"].admin()
    rows = {x["entry_type"]: x for x in adm.get("/api/v1/sync/quarantine").json()}
    assert rows["cash_move"]["money_claim"] == {"claimed_total_cents": None, "claimed_cash_cents": 700}
    assert rows["drawer_open"]["money_claim"]["claimed_cash_cents"] == 1_000
    for x in rows.values():
        assert adm.post(f"/api/v1/sync/quarantine/{x['id']}/dismiss", {"note": "loetud käsitsi"}).status_code == 200
    assert [x["entry_type"] for x in adm.get("/api/v1/sync/quarantine?include_dismissed=true").json()] == ["cash_move"]
    day = shop["w"].clock().date().isoformat()
    z = adm.get(f"/api/v1/admin/day-closures/preview?location_id={shop['loc']}&business_date={day}").json()
    assert z["offline_review"]["location_count"] == 1
    assert r13(shop)["status"] != "ok"


def test_a_day_with_a_z_takes_no_shift(shop, till, kati):
    w = shop["w"]
    day = w.clock().date().isoformat()
    till.up = False
    open_drawer(kati, shop["reg"], 1_000)
    till.up = True
    w.clock.at += timedelta(hours=1)
    assert w.admin().post("/api/v1/admin/day-closures",
                          {"location_id": shop["loc"], "business_date": day}).status_code == 201
    assert deliver(till) == ["quarantined"]
    assert waiting(shop) == [("drawer_open", "day_closed")]
    assert central(shop, DrawerSession) == []


# --------------------------------------------------------- a till that lies


@pytest.fixture
def forge(shop):
    """Hand-made entries of the enrolled device behind ``shop['till']``."""
    w, dev = shop["w"], shop["till"].get("/api/v1/auth/me").json()["device_id"]
    state = {"seq": 0, "prev": journal.GENESIS, "open": None}

    def send(kind, **fields):
        state["seq"] += 1
        version = json.loads(_push(shop["till"], dev)["authority"]["body"])["version"]
        payload = {"register_code": "L1R1", "cashier_id": shop["cashier"], "authority_version": version,
                   **({} if kind == "drawer_open" else {"drawer_entry_id": state["open"]}), **fields}
        item = _wire(dev, w.clock, payload, seq=state["seq"], prev=state["prev"], kind=kind)
        state["prev"] = item["entry"]["hash"]
        if kind == "drawer_open":
            state["open"] = item["entry"]["id"]
        [res] = _push(shop["till"], dev, item)["results"]
        return res["status"], res.get("reason") or ""
    return send


OUT = {"direction": "out", "amount_cents": 500, "reason_code": "OTHER", "reason_text": "pangakott"}


def test_cash_out_and_a_difference_need_a_manager_who_is_someone_else(shop, forge):
    assert forge("drawer_open", opening_float_cents=1_000)[0] == "accepted"
    short = {"counted_cents": 400, "expect": {"expected_cents": 500, "variance_cents": -100}}
    for who in (None, shop["cashier"], shop["cook"], "nobody"):
        for kind, fields in (("cash_move", OUT), ("drawer_close", short)):
            status, reason = forge(kind, approved_by=who, **fields)
            assert (status, "no manager or owner approved" in reason) == ("quarantined", True), reason
    assert forge("cash_move", approved_by=shop["manager"], **OUT)[0] == "accepted"
    assert forge("cash_move", **{**OUT, "direction": "in"})[0] == "accepted"
    assert forge("cash_move", approved_by=shop["manager"], **OUT)[0] == "accepted"
    assert forge("drawer_close", approved_by=shop["manager"], **short)[0] == "accepted"
    [c] = central(shop, DrawerSession)
    assert (c.expected_cents, c.counted_cents, c.variance_cents) == (500, 400, -100)


@pytest.mark.parametrize("kind, fields, reason", [
    ("drawer_open", {"opening_float_cents": 1_000, "cashier_id": "nobody"}, "not allowed on this register"),
    ("drawer_open", {"opening_float_cents": 1_000, "register_code": "L1R2"}, "device_binding"),
    ("drawer_open", {"opening_float_cents": -1}, "opening_float_cents"),
    ("drawer_open", {"opening_float_cents": 10.0}, "opening_float_cents"),
    ("drawer_open", {"opening_float_cents": True}, "opening_float_cents"),
    ("drawer_open", {}, "opening_float_cents"),
    ("cash_move", {**OUT, "direction": "in", "amount_cents": 0}, "amount_cents"),
    ("cash_move", {**OUT, "direction": "in", "amount_cents": "5"}, "amount_cents"),
    ("cash_move", {**OUT, "direction": "in", "reason_text": " "}, "reason_text"),
    ("cash_move", {**OUT, "direction": "in", "drawer_entry_id": None}, "shift_unknown"),
    ("cash_move", {**OUT, "direction": "in", "drawer_entry_id": ["x"]}, "shift_unknown"),
    ("drawer_close", {"counted_cents": 900, "expect": {"expected_cents": 1_000, "variance_cents": 0}}, "variance"),
    ("drawer_close", {"counted_cents": 1_000}, "expect"),
    ("drawer_close", {"counted_cents": 1_000, "note": 5, "expect": {"expected_cents": 1_000, "variance_cents": 0}}, "note"),
])
def test_a_false_or_broken_entry_changes_no_drawer(shop, forge, kind, fields, reason):
    if kind != "drawer_open":
        assert forge("drawer_open", opening_float_cents=1_000)[0] == "accepted"
    status, why = forge(kind, **fields)
    assert status == "quarantined" and reason in why, why
    assert [(d.status, d.cash_in_cents, d.cash_out_cents) for d in central(shop, DrawerSession)] == \
        ([] if kind == "drawer_open" else [("open", 0, 0)])
    assert central(shop, DrawerCashMovement) == []


def test_a_waiter_opens_no_drawer(shop, forge):
    w = shop["w"]
    waiter = w.staff(w.admin(), "Liis", [("waiter", shop["loc"])], "6283")
    status, why = forge("drawer_open", opening_float_cents=0, cashier_id=waiter)
    assert status == "quarantined" and "did not allow drawer" in why, why
    assert central(shop, DrawerSession) == []


def test_another_tills_shift_cannot_be_touched(shop, till, kati, forge):
    open_drawer(kati, shop["reg"], 1_000)
    assert deliver(till) == ["acked"]
    [entry] = till.rows(DeviceJournalEntry)
    status, why = forge("cash_move", **{**OUT, "direction": "in"}, drawer_entry_id=entry.id)
    assert (status, "shift_unknown" in why) == ("quarantined", True)
    assert central(shop, DrawerCashMovement) == []


# -------------------------------------------------------------- the till itself


def test_a_till_past_its_limit_opens_no_shift_but_can_count_the_open_one(shop, till, kati):
    d = open_drawer(kati, shop["reg"], 1_000)["id"]
    till.up = False
    with till.f.begin() as s:
        from axar_pos.models import EdgeSyncState
        st = s.scalar(select(EdgeSyncState))
        st.last_contact_at = shop["w"].clock() - timedelta(hours=st.offline_limit_hours, minutes=1)
    assert move(kati, d, "in", 100).status_code == 201
    assert close(kati, d, 1_100).status_code == 200
    r = kati.post("/api/v1/drawer/open", {"register_id": shop["reg"], "opening_float_cents": 0})
    assert (r.status_code, r.json()["error"]) == (423, "offline_limit_exceeded"), r.text


def test_at_the_centre_a_drawer_writes_no_journal(shop):
    d = open_drawer(shop["till"], shop["reg"], 1_000)["id"]
    move(shop["till"], d, "in", 5)
    close(shop["till"], d, 1_005)
    assert central(shop, DeviceJournalEntry) == [] and central(shop, SyncOutbox) == []
    assert central(shop, Refund) == []
