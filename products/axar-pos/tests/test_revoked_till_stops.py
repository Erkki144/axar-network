"""A till that a manager revoked stops selling and refunding as soon as the centre says so. Before: a signed-in
cashier went on up to 72 hours, the centre took none of it, and another till could refund the same sale again."""

from datetime import timedelta

import pytest
from test_auth import open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_drawer_sync import MART, close, deliver
from test_edge_login import KATI
from test_edge_setup import central, make_till, refused, till  # noqa: F401 - fixtures
from test_refund_at_its_till import other, revoke  # noqa: F401 - fixture
from test_refund_at_its_till import refund as refund_at_centre, allow
from test_till_bills import kati, reg, start_bill  # noqa: F401 - fixture

from axar_pos import edge_sync
from axar_pos.models import Refund, Sale, SyncOutbox


def round_(till):
    return edge_sync.Runner(till.app.state.request_factory, till.settings).round()


def status(cl):
    r = cl.get("/api/v1/sync/status")
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def sold(shop, till, kati):
    drawer = open_drawer(kati, reg(till), 1_000)["id"]
    assert kati.sell(reg(till)).status_code == 201
    deliver(till)
    return drawer


def ask_refund(kati, till):
    body = {"register_id": reg(till), "lines": [{"line_no": 1, "quantity": 1, "disposition": "none"}], "reason": "külm kohv"}
    sale = till.rows(Sale)[0].id
    a = kati.post("/api/v1/auth/approvals", {"action": "refund", "pin": MART, "request": {"sale_id": sale, **body}})
    return kati.post(f"/api/v1/sales/{sale}/refunds", body,
                     {"Idempotency-Key": "refund-revoked", "X-Approval-Id": a.json().get("approval_id", "none")})


def test_a_signed_in_cashier_can_neither_sell_nor_refund_any_more(shop, till, kati, other, sold):
    bill = start_bill(kati, till)
    [sale] = central(shop, Sale)
    revoke(shop, sale)
    shop["w"].clock.at += timedelta(minutes=6)                       # nothing to send: the next check-in tells it
    assert round_(till).state == "blocked"
    refused(kati.sell(reg(till)), 423, "till_revoked")
    refused(ask_refund(kati, till), 423, "till_revoked")
    refused(kati.post(f"/api/v1/orders/{bill}/payments", {"method": "card", "register_id": reg(till), "amount_cents": 500,
                                                           "expected_total_cents": 500}, {"Idempotency-Key": "pay-revoked"}),
            423, "till_revoked")
    assert len(till.rows(Sale)) == 1 and till.rows(Refund) == []
    assert refund_at_centre(other, sale, allow(other, sale, qty=1), qty=1).status_code == 201     # once, there
    st = status(kati)
    assert (st["blocked"], st["reason"], st["limit_hours"], st["queue"]["pending"]) == (True, "till_revoked", None, 0)


def test_the_drawer_can_still_be_counted_and_unsent_entries_are_kept_and_counted(shop, till, kati, sold):
    till.up = False
    assert kati.sell(reg(till)).status_code == 201
    revoke(shop, central(shop, Sale)[0])
    till.up = True
    assert round_(till).state == "blocked"                      # it had something to send: at once
    assert close(kati, sold, 1_500).status_code == 200
    assert [r.status for r in till.rows(SyncOutbox)][-2:] == ["pending", "pending"]
    assert status(kati)["queue"]["pending"] == 2 and len(central(shop, Sale)) == 1


def test_it_stays_stopped_after_a_restart_and_nobody_signs_in_without_the_centre(shop, till, kati, sold):
    revoke(shop, central(shop, Sale)[0])
    shop["w"].clock.at += timedelta(minutes=6)
    round_(till)
    till.up = False
    till.start()
    r = till.http.post("/api/v1/auth/pin-login", json={"pin": KATI}, headers={"X-Device-Token": till.token})
    refused(r, 423, "till_revoked")
    refused(kati.__class__(till.http, kati.token, till.token).sell(reg(till)), 423, "till_revoked")


@pytest.mark.parametrize("answer", [(401, None), (401, {"error": "unauthorized"}), (401, {"message": "log in to the network"}),
                                    (403, {"error": "device_revoked"}), (200, {"error": "device_revoked"}), (503, None)])
def test_no_other_answer_stops_a_till(shop, till, kati, sold, answer):
    """A proxy, a sign-in page, or a centre restored from a backup that does not know this till."""
    till.tamper = lambda st, d: answer
    assert kati.sell(reg(till)).status_code == 201
    try:
        round_(till)
    except Exception as e:                                      # noqa: BLE001 - the thread reports it and goes on
        assert not isinstance(e, AssertionError)
    till.tamper = lambda st, d: (st, d)
    assert status(kati)["blocked"] is False and kati.sell(reg(till)).status_code == 201


def test_the_centre_says_it_only_for_a_revoked_device(shop, till, kati, sold):
    w = shop["w"]
    push = lambda token: w.c.post("/api/v1/sync/push", json={"device_id": "x", "entries": []}, headers={"X-Device-Token": token})  # noqa: E731
    assert (push("a" * 43).status_code, push("a" * 43).json()["error"]) == (401, "unauthorized")
    token = till.token
    assert push(token).json()["error"] != "device_revoked"
    revoke(shop, central(shop, Sale)[0])
    assert (push(token).status_code, push(token).json()["error"]) == (401, "device_revoked")


def test_the_real_wire_carries_the_answer(shop, till, kati, sold):
    from test_edge_sync import Listening
    revoke(shop, central(shop, Sale)[0])
    srv = Listening(shop["w"].app)
    try:
        send = edge_sync.over_http(f"http://127.0.0.1:{srv.port}", till.token)
        st, data = send({"device_id": till.settings.edge_device_id, "entries": []})
    finally:
        srv.stop()
    assert (st, data["error"]) == (401, "device_revoked")
