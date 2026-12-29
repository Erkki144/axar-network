"""#48 slice 2: card sales are refunded to the card through the terminal adapter.

SIMULATED provider (recorded sandbox) only. Money rules proven here:
- the terminal is asked for exactly the refund's priced total (same plan as cash);
- the refund is written ONLY after the terminal approved it; declined / never
  sent writes no refund and moves no counter;
- a lost answer is retried with the same Idempotency-Key and the provider
  refunds once (one provider row, one refund);
- no cash leaves the drawer; X report shows the refund under card;
- one open card refund per sale, so units are never sent back twice;
- reconciliation stays clean after every path.
Runs on SQLite and PostgreSQL (RLS)."""

import uuid
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import func, select, update

from axar_pos.models import CardRefundAttempt, MockTerminalRefund, Refund
from axar_pos.terminals import RefundRequest, flow
from axar_pos.terminals.base import Capabilities, Status, TerminalResult, TerminalTimeout, TerminalUnavailable
from axar_pos.terminals.recorded import RecordedSandboxTerminal
from test_payments import open_bill, pay
from roworder import as_written


def card_sale(a, lines=(("KOHV", 2),), total=500):
    o = open_bill(a, list(lines))
    r = pay(a, o["id"], "card", total, total)
    assert r.status_code == 201, r.text
    sale_id = r.json()["bill"]["sale_id"]
    assert sale_id and a.get(f"/api/v1/sales/{sale_id}").json()["payment_method"] == "card"
    return sale_id, r.json()["payment"]["id"]


def refund(a, sale_id, lines, key=None, simulate=None, reason="klient tagastas"):
    body = {"register_id": a.register_id(), "lines": [{"line_no": n, "quantity": q} for n, q in lines],
            "reason": reason, **({"simulate": simulate} if simulate else {})}
    return a.as_role("manager").post(f"/api/v1/sales/{sale_id}/refunds", body,
                                     headers={"Idempotency-Key": key or str(uuid.uuid4())})


def provider_refunds(app, payment_id):
    with app.state.session_factory() as s:
        return [(r.result, r.amount_cents) for r in s.scalars(
            select(MockTerminalRefund).where(MockTerminalRefund.payment_id == payment_id)
            .order_by(*as_written(MockTerminalRefund)))]


def refunds_of(app, sale_id):
    with app.state.session_factory() as s:
        return list(s.scalars(select(Refund).where(Refund.original_sale_id == sale_id)))


def recon_ok(a):
    rep = a.as_role("manager").get("/api/v1/admin/reconciliation").json()
    assert rep["ok"] is True, [c for c in rep["checks"] if c["status"] == "fail"]


def r4(a):
    rep = a.as_role("manager").get("/api/v1/admin/reconciliation").json()
    return next(c for c in rep["checks"] if c["check"] == "R4.refunds")


def refunded_qty(a, sale_id):
    return [ln["refunded_quantity"] for ln in a.get(f"/api/v1/sales/{sale_id}").json()["lines"]]


# ------------------------------------------------------------- approve


def test_card_refund_goes_back_to_the_card_and_never_touches_the_drawer(a, app):
    d = a.open_drawer(5000)
    sale_id, pid = card_sale(a)
    r = refund(a, sale_id, [(1, 1)], key="card-refund-0001")
    assert r.status_code == 201, r.text
    out = r.json()
    assert (out["payment_method"], out["total_cents"], out["cash_paid_cents"], out["cash_rounding_cents"]) \
        == ("card", 250, 0, 0)
    assert out["vat_cents"] == 49 and out["net_cents"] == 201           # 2 × 2,50 @ 24 % = 97 VAT; half_up(97/2)
    assert provider_refunds(app, pid) == [("approved", 250)]
    dr = a.drawer()
    assert (dr["cash_refunds_cents"], dr["expected_cents"]) == (0, 5000)
    x = a.get(f"/api/v1/drawer/{d['id']}/x-report").json()
    assert x["refund_by_method"] == {"cash": 0, "card": 250, "transfer": 0}
    assert x["refund_count"] == 1 and x["net_cents"] == 500 - 250
    # Replay with the same key: the same refund, the terminal is not asked again.
    again = refund(a, sale_id, [(1, 1)], key="card-refund-0001")
    assert again.status_code == 200 and again.json()["id"] == out["id"]
    assert again.headers["Idempotent-Replayed"] == "true"
    assert provider_refunds(app, pid) == [("approved", 250)]
    with app.state.session_factory() as s:
        att = s.scalar(select(CardRefundAttempt))
        assert (att.status, att.refund_id, att.amount_cents) == ("done", out["id"], 250)
    receipt = a.get(f"/api/v1/refunds/{out['id']}/receipt.txt").text
    assert "Kaardile tagasi" in receipt and "2,50" in receipt and "Sularahas välja" not in receipt
    recon_ok(a)
    close = a.post(f"/api/v1/drawer/{d['id']}/close", {"counted_cents": 5000})
    assert close.status_code == 200 and close.json()["variance_cents"] == 0


def test_full_card_refund_in_two_parts_equals_the_card_payment_then_nothing_more(a, app):
    a.open_drawer(0)
    sale_id, pid = card_sale(a, [("KOHV", 2), ("SAI", 1)], 699)
    assert refund(a, sale_id, [(1, 1)]).status_code == 201
    assert refund(a, sale_id, [(1, 1), (2, 1)]).status_code == 201
    assert sum(r.total_cents for r in refunds_of(app, sale_id)) == 699   # exactly the card payment
    assert sum(amount for _, amount in provider_refunds(app, pid)) == 699
    over = refund(a, sale_id, [(1, 1)])
    assert over.status_code == 409 and over.json()["error"] == "over_refund"
    with app.state.session_factory() as s:                              # refused before any attempt
        assert s.scalar(select(func.count(CardRefundAttempt.id))) == 2
    recon_ok(a)


# ------------------------------------------------------- declined / offline


def test_declined_card_refund_writes_nothing_and_needs_a_new_refund(a, app):
    a.open_drawer(0)
    sale_id, pid = card_sale(a)
    r = refund(a, sale_id, [(1, 2)], key="card-refund-decl", simulate="declined")
    assert r.status_code == 422 and r.json()["error"] == "card_refund_declined"
    assert refunds_of(app, sale_id) == [] and refunded_qty(a, sale_id) == [0]
    assert provider_refunds(app, pid) == [("declined", 500)]
    same = refund(a, sale_id, [(1, 2)], key="card-refund-decl")       # the same key stays declined
    assert same.status_code == 422 and same.json()["error"] == "card_refund_declined"
    assert provider_refunds(app, pid) == [("declined", 500)]
    ok = refund(a, sale_id, [(1, 2)])
    assert ok.status_code == 201 and ok.json()["total_cents"] == 500
    assert provider_refunds(app, pid) == [("declined", 500), ("approved", 500)]
    recon_ok(a)


def test_terminal_offline_refunds_nothing_and_stores_nothing_at_the_provider(a, app):
    a.open_drawer(0)
    sale_id, pid = card_sale(a)
    r = refund(a, sale_id, [(1, 1)], simulate="offline")
    assert r.status_code == 422 and r.json()["error"] == "card_refund_declined"
    assert provider_refunds(app, pid) == [] and refunds_of(app, sale_id) == []
    assert refund(a, sale_id, [(1, 1)]).status_code == 201
    recon_ok(a)


# ------------------------------------------------- lost answer, then retry


def test_lost_answer_blocks_other_refunds_and_same_key_retry_refunds_once(a, app):
    a.open_drawer(0)
    sale_id, pid = card_sale(a)
    r = refund(a, sale_id, [(1, 1)], key="card-refund-lost", simulate="timeout")
    assert r.status_code == 409 and r.json()["error"] == "card_refund_unknown"
    # The provider DID refund, the POS does not know yet: nothing is booked ...
    assert provider_refunds(app, pid) == [("approved", 250)]
    assert refunds_of(app, sale_id) == [] and refunded_qty(a, sale_id) == [0]
    # ... and no other card refund of this sale may start meanwhile.
    other = refund(a, sale_id, [(1, 1)])
    assert other.status_code == 409 and other.json()["error"] == "card_refund_in_progress"
    pending = r4(a)                                                        # not wrong, not finished
    assert pending["status"] == "warning" and pending["pending"][0]["amount_cents"] == 250
    retry = refund(a, sale_id, [(1, 1)], key="card-refund-lost")           # simulate is not in the hash
    assert retry.status_code == 201, retry.text
    assert provider_refunds(app, pid) == [("approved", 250)]               # refunded ONCE
    assert [x.total_cents for x in refunds_of(app, sale_id)] == [250]
    changed = refund(a, sale_id, [(1, 2)], key="card-refund-lost")
    assert changed.status_code == 409 and changed.json()["error"] == "idempotency_key_reused"
    recon_ok(a)


def test_approved_but_drawer_closed_is_kept_and_recorded_by_the_same_key(a, app, monkeypatch):
    d = a.open_drawer(0)
    sale_id, pid = card_sale(a)
    real = RecordedSandboxTerminal.refund

    def close_drawer_first(self, req):
        assert a.post(f"/api/v1/drawer/{d['id']}/close", {"counted_cents": 0}).status_code == 200
        return real(self, req)

    monkeypatch.setattr(RecordedSandboxTerminal, "refund", close_drawer_first)
    r = refund(a, sale_id, [(1, 1)], key="card-refund-late")
    assert r.status_code == 409 and r.json()["error"] == "card_refund_unrecorded"
    assert "2.50" in r.json()["message"] or "2.50" in r.text
    monkeypatch.undo()
    assert provider_refunds(app, pid) == [("approved", 250)] and refunds_of(app, sale_id) == []
    with app.state.session_factory() as s:
        assert s.scalar(select(CardRefundAttempt.status)) == "approved"
    unbooked = r4(a)                                                       # money left, not booked: a fault
    assert unbooked["status"] == "fail" and "not booked" in unbooked["problems"][0]["reason"]
    a.open_drawer(0)
    ok = refund(a, sale_id, [(1, 1)], key="card-refund-late")
    assert ok.status_code == 201 and ok.json()["total_cents"] == 250
    assert provider_refunds(app, pid) == [("approved", 250)]               # not asked again
    recon_ok(a)


# --------------------------------------------------------------- refusals


def test_cash_sale_refuses_simulate_and_card_sale_never_pays_cash(a, app):
    a.open_drawer(5000)
    cash = a.sell([("KOHV", 1)], 250).json()
    r = refund(a, cash["id"], [(1, 1)], simulate="approved")
    assert r.status_code == 422 and r.json()["error"] == "invalid_refund"
    sale_id, _ = card_sale(a)
    assert refund(a, sale_id, [(1, 1)]).json()["cash_paid_cents"] == 0
    assert a.drawer()["cash_refunds_cents"] == 0


def test_card_refund_needs_an_open_drawer_and_a_manager(a, app):
    d = a.open_drawer(0)
    sale_id, pid = card_sale(a)
    assert a.post(f"/api/v1/drawer/{d['id']}/close", {"counted_cents": 0}).status_code == 200
    r = refund(a, sale_id, [(1, 1)])
    assert r.status_code == 409 and r.json()["error"] == "no_open_drawer"
    a.open_drawer(0)
    body = {"register_id": a.register_id(), "lines": [{"line_no": 1, "quantity": 1}], "reason": "klient tagastas"}
    r = a.post(f"/api/v1/sales/{sale_id}/refunds", body, headers={"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 403
    assert provider_refunds(app, pid) == []


def test_other_tenant_cannot_refund_a_card_sale(a, b, app):
    a.open_drawer(0)
    b.open_drawer(0)
    sale_id, pid = card_sale(a)
    r = refund(b, sale_id, [(1, 1)])
    assert r.status_code == 404
    assert provider_refunds(app, pid) == []


# ------------------------------------------------------------ concurrency


def test_parallel_card_refunds_never_send_more_than_was_paid(a, app):
    a.open_drawer(0)
    sale_id, pid = card_sale(a, [("KOHV", 4)], 1000)
    with ThreadPoolExecutor(8) as pool:
        rs = list(pool.map(lambda _: refund(a, sale_id, [(1, 1)]), range(8)))
    codes = sorted(r.status_code for r in rs)
    assert set(codes) <= {201, 409}, [r.text for r in rs if r.status_code not in (201, 409)]
    booked = sum(r.total_cents for r in refunds_of(app, sale_id))
    sent = sum(amount for result, amount in provider_refunds(app, pid) if result == "approved")
    assert booked == sent == 250 * codes.count(201) <= 1000
    recon_ok(a)


# --------------------------------------------------- flow + provider rules


class _Fake:
    name = "fake"

    def __init__(self, behaviour):
        self.behaviour = behaviour

    def capabilities(self):
        return Capabilities(refund=True)

    def refund(self, req):
        return self.behaviour(req)


def _req(amount=250):
    return RefundRequest(refund_id="r" * 12, original_attempt_id="p" * 12, amount_cents=amount)


def test_flow_refund_maps_provider_answers_conservatively():
    ok = lambda req: TerminalResult(req.refund_id, Status.APPROVED, req.amount_cents)   # noqa: E731
    assert flow.refund(_Fake(ok), _req()).pos_status == "refunded"
    wrong_amount = lambda req: TerminalResult(req.refund_id, Status.APPROVED, 999)       # noqa: E731
    assert flow.refund(_Fake(wrong_amount), _req()).pos_status == "unknown"            # never trusted
    other_id = lambda req: TerminalResult("x" * 12, Status.APPROVED, req.amount_cents)   # noqa: E731
    assert flow.refund(_Fake(other_id), _req()).pos_status == "unknown"
    declined = lambda req: TerminalResult(req.refund_id, Status.DECLINED, req.amount_cents)  # noqa: E731
    assert flow.refund(_Fake(declined), _req()).pos_status == "declined"

    def raise_(exc):
        def f(_req):
            raise exc
        return f
    assert flow.refund(_Fake(raise_(TerminalTimeout("lost"))), _req()).pos_status == "unknown"
    assert flow.refund(_Fake(raise_(TerminalUnavailable("off"))), _req()).pos_status == "not_sent"
    assert flow.refund(_Fake(raise_(ValueError("too much"))), _req()).pos_status == "declined"


def test_recorded_provider_refund_is_idempotent_and_capped(a, app):
    a.open_drawer(0)
    _, pid = card_sale(a, [("KOHV", 4)], 1000)
    t = RecordedSandboxTerminal(app.state.engine if hasattr(app.state, "engine") else
                                app.state.session_factory().get_bind(), "t-a")
    first = RefundRequest(str(uuid.uuid4()), pid, 600)
    assert t.refund(first) == t.refund(first)                               # same refund id = one refund
    assert flow.refund(t, RefundRequest(str(uuid.uuid4()), pid, 401)).pos_status == "declined"   # 600 + 401
    assert flow.refund(t, RefundRequest(str(uuid.uuid4()), pid, 400)).pos_status == "refunded"   # the rest
    assert sorted(provider_refunds(app, pid)) == [("approved", 400), ("approved", 600)]
    reused = RefundRequest(first.refund_id, pid, 100)
    assert flow.refund(t, reused).pos_status == "declined"                 # an id never changes amount
    assert flow.refund(t, RefundRequest(str(uuid.uuid4()), "no-such-attempt", 1)).pos_status == "declined"


def test_reconciliation_catches_a_card_refund_that_does_not_match_the_terminal(a, app):
    a.open_drawer(0)
    sale_id, pid = card_sale(a)
    assert refund(a, sale_id, [(1, 1)]).status_code == 201
    assert r4(a)["status"] == "ok"
    with app.state.session_factory() as s:                    # tamper: the terminal "sent back" 2,00
        s.execute(update(CardRefundAttempt).values(amount_cents=200))
        s.commit()
    bad = r4(a)
    assert bad["status"] == "fail" and "one matching terminal refund" in bad["problems"][0]["reason"]
    with app.state.session_factory() as s:                    # and money the till does not know about
        s.execute(update(CardRefundAttempt).values(amount_cents=250, status="declined"))
        s.commit()
    reasons = [p["reason"] for p in r4(a)["problems"]]
    assert any("does not know about" in r for r in reasons)


def test_double_tap_while_the_terminal_works_is_told_to_wait_and_the_terminal_is_asked_once(a, app, monkeypatch):
    a.open_drawer(0)
    sale_id, pid = card_sale(a)
    real, calls, inner = RecordedSandboxTerminal.refund, [], []

    def second_tap_meanwhile(self, req):
        calls.append(req.refund_id)
        if len(calls) == 1:
            inner.append(refund(a, sale_id, [(1, 1)], key="card-refund-tap"))
        return real(self, req)

    monkeypatch.setattr(RecordedSandboxTerminal, "refund", second_tap_meanwhile)
    first = refund(a, sale_id, [(1, 1)], key="card-refund-tap")
    assert first.status_code == 201, first.text
    assert inner[0].status_code == 409 and inner[0].json()["error"] == "card_refund_in_progress"
    assert len(calls) == 1 and provider_refunds(app, pid) == [("approved", 250)]
    after = refund(a, sale_id, [(1, 1)], key="card-refund-tap")          # once done: a plain replay
    assert after.status_code == 200 and after.json()["id"] == first.json()["id"]
    recon_ok(a)
