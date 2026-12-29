"""F82: with real customers a simulated card must never count as money.

The pilot profile starts only on PostgreSQL, so here the running app is switched to it."""

import pytest
from sqlalchemy import func, select

from axar_pos.models import CardRefundAttempt, MockTerminalTxn, Payment, Refund, Sale
from test_card_refunds import card_sale, refund
from test_payments import bill, open_bill, pay


def count(app, model):
    with app.state.session_factory() as s:
        return s.scalar(select(func.count()).select_from(model))


@pytest.fixture
def pilot(app):
    return lambda: setattr(app.state.settings, "profile", "pilot")


@pytest.mark.parametrize("answer", ["approved", "declined", "timeout", "offline"])
def test_a_card_payment_is_refused_and_the_bill_stays_open_for_cash(a, app, pilot, answer):
    a.open_drawer()
    o = open_bill(a, [("KOHV", 2)])
    pilot()
    r = pay(a, o["id"], "card", 500, 500, simulate=answer)
    assert (r.status_code, r.json()["error"]) == (409, "card_terminal_missing")
    assert "sularaha" in r.json()["message"]
    assert count(app, Payment) == count(app, MockTerminalTxn) == count(app, Sale) == 0
    assert bill(a, o["id"])["remaining_cents"] == 500
    assert pay(a, o["id"], "cash", 500, 500, tendered_cents=500).status_code == 201
    assert count(app, Sale) == 1


def test_a_card_payment_recorded_before_is_still_answered_the_same(a, app, pilot):
    a.open_drawer()
    o = open_bill(a, [("KOHV", 2)])
    first = pay(a, o["id"], "card", 500, 500, key="same-key-0001")
    assert first.status_code == 201
    pilot()
    again = pay(a, o["id"], "card", 500, 500, key="same-key-0001")
    assert again.status_code == 200 and again.json()["payment"]["id"] == first.json()["payment"]["id"]


def test_a_card_refund_is_refused_and_nothing_is_written(a, app, pilot):
    a.open_drawer()
    sid, _ = card_sale(a)
    pilot()
    r = refund(a, sid, [(1, 1)])
    assert (r.status_code, r.json()["error"]) == (409, "card_terminal_missing")
    assert count(app, Refund) == count(app, CardRefundAttempt) == 0


def test_a_card_refund_already_sent_out_still_gets_its_answer(a, app, pilot):
    """Otherwise the till would take "no terminal" as proof that nothing happened (F83)."""
    a.open_drawer()
    sid, _ = card_sale(a)
    lost = refund(a, sid, [(1, 1)], key="refund-key-01", simulate="timeout")
    assert lost.json()["error"] == "card_refund_unknown", lost.text
    pilot()
    again = refund(a, sid, [(1, 1)], key="refund-key-01", simulate="timeout")
    assert again.json().get("error") != "card_terminal_missing", again.text
