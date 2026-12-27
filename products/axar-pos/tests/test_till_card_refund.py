"""#48 / #81: money a till sent back to a card without the centre is recorded there as a card refund.
Before: the entry did not say it went to a card; the centre tried it as cash and it waited for ever.

Two real nodes with real identity. Every expected sum is written out here, not read back from the till."""

import json
import uuid

import pytest
from sqlalchemy import select
from test_auth import open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_drawer_sync import approve, close, deliver, retry, set_price, waiting
from test_edge_setup import central, make_till, till  # noqa: F401 - fixtures
from test_late_entry_own_shift import office_close
from test_offline_device_binding import _wire
from test_till_bills import by_card, drawers, failed_checks, kati, reg, start_bill, tender  # noqa: F401 - fixture

from axar_pos import closing, journal
from axar_pos.models import (CardRefundAttempt, DayClosure, DeviceInbox, MockTerminalRefund, OutboxEvent, Payment,
                             Refund, Sale, SyncOutbox)


def give_back(cl, till, qty=1, status=201, **kw):
    [sale] = till.rows(Sale)
    body = {"register_id": reg(till), "lines": [{"line_no": 1, "quantity": qty, "disposition": "none"}], "reason": "külm kohv"}
    r = cl.post(f"/api/v1/sales/{sale.id}/refunds", {**body, **kw},
                {"Idempotency-Key": f"refund-{uuid.uuid4()}", **approve(cl, "refund", {"sale_id": sale.id, **body})})
    assert r.status_code == status, r.text
    return r.json()


def refunds(shop):
    return sorted((r.payment_method, r.total_cents, r.card_refund_cents, r.cash_paid_cents) for r in central(shop, Refund))


def split_bill(kati, till):
    """5,00: 3,00 by card and 2,00 in cash."""
    order = start_bill(kati, till)
    tender(kati, till, order, "card", 300, 500)
    tender(kati, till, order, "cash", 200, 500)


def test_a_card_refund_made_without_the_centre_is_recorded_there(shop, till, kati):
    open_drawer(kati, reg(till), 1_000)
    till.up = False
    by_card(kati, till)
    there = give_back(kati, till)
    [made] = till.rows(CardRefundAttempt)
    till.up = True
    deliver(till)
    assert waiting(shop) == []
    [r] = central(shop, Refund)
    assert (r.payment_method, r.total_cents, r.card_refund_cents, r.cash_paid_cents, r.cash_rounding_cents) == ("card", 250, 250, 0, 0)
    assert (r.refund_label, r.vat_cents) == (there["refund_label"], there["vat_cents"])
    [a] = central(shop, CardRefundAttempt)
    [p] = central(shop, Payment)
    assert (a.id, a.status, a.amount_cents, a.payment_id, a.refund_id, a.provider_ref) == \
        (made.id, "done", 250, p.id, r.id, made.provider_ref)
    assert central(shop, MockTerminalRefund) == []              # the centre asked no terminal
    [d] = drawers(shop)
    assert (d.cash_refunds_cents, d.refund_count) == (0, 0)
    [ev] = central(shop, OutboxEvent, OutboxEvent.type == "pos.refund.completed")
    assert (json.loads(ev.payload)["payment_method"], json.loads(ev.payload)["cash_paid_cents"]) == ("card", 0)
    assert failed_checks(shop) == []


def test_a_split_sale_goes_back_to_the_card_first_and_then_in_cash(shop, till, kati):
    d = open_drawer(kati, reg(till), 1_000)["id"]
    till.up = False
    split_bill(kati, till)
    give_back(kati, till)                                       # 2,50 to the card
    give_back(kati, till)                                       # 0,50 to the card, 2,00 in cash
    assert close(kati, d, 1_000).status_code == 200
    till.up = True
    deliver(till)
    assert waiting(shop) == []
    assert refunds(shop) == [("mixed", 250, 50, 200), ("mixed", 250, 250, 0)]
    [c] = drawers(shop)
    assert (c.cash_sales_cents, c.cash_refunds_cents, c.refund_count, c.expected_cents, c.variance_cents, c.note) == \
        (200, 200, 2, 1_000, 0, None)
    assert failed_checks(shop) == []


def test_a_refund_after_the_card_part_is_used_up_is_cash_only(shop, till, kati):
    open_drawer(kati, reg(till), 1_000)
    order = start_bill(kati, till)
    tender(kati, till, order, "card", 250, 500)
    tender(kati, till, order, "cash", 250, 500)
    give_back(kati, till)
    give_back(kati, till)
    deliver(till)
    assert waiting(shop) == [] and refunds(shop) == [("mixed", 250, 0, 250), ("mixed", 250, 250, 0)]
    assert len(central(shop, CardRefundAttempt)) == 1 and failed_checks(shop) == []


def test_sending_it_again_records_it_once(shop, till, kati):
    open_drawer(kati, reg(till), 1_000)
    by_card(kati, till)
    give_back(kati, till)
    deliver(till)
    with till.f.begin() as s:
        for row in s.scalars(select(SyncOutbox)):
            row.status = "pending"
    deliver(till)
    with shop["w"].app.state.session_factory.begin() as s:      # a restored inbox: the refund is there, the entry waits
        row = s.scalar(select(DeviceInbox).where(DeviceInbox.entry_type == "refund"))
        row.status, row.sale_id = "quarantined", None
    assert retry(shop, "refund")["sale_id"] == central(shop, Refund)[0].id
    assert [len(central(shop, m)) for m in (Refund, CardRefundAttempt)] == [1, 1]


def test_a_refund_the_terminal_declined_is_not_sent(shop, till, kati):
    open_drawer(kati, reg(till), 1_000)
    by_card(kati, till)
    give_back(kati, till, status=422, simulate="declined")
    deliver(till)
    assert waiting(shop) == [] and central(shop, Refund) == [] and central(shop, CardRefundAttempt) == []


def test_it_waits_for_its_sale_and_then_for_the_earlier_refund(shop, till, kati):
    open_drawer(kati, reg(till), 1_000)
    split_bill(kati, till)
    give_back(kati, till)
    give_back(kati, till)
    set_price(shop, 300)                                        # as if the centre always had 3,00: no proof
    deliver(till)
    set_price(shop, 250)
    assert [t for t, _ in waiting(shop)] == ["sale", "refund", "refund"]
    first, second = sorted(central(shop, DeviceInbox, DeviceInbox.entry_type == "refund"), key=lambda x: x.seq)
    adm = shop["w"].admin()
    assert adm.post(f"/api/v1/sync/quarantine/{first.id}/retry").status_code == 409
    retry(shop, "sale")
    r = adm.post(f"/api/v1/sync/quarantine/{second.id}/retry")
    assert r.status_code == 409 and "card_refund_mismatch" in r.text and central(shop, Refund) == []
    for x in (first, second):
        assert adm.post(f"/api/v1/sync/quarantine/{x.id}/retry").status_code == 200
    assert refunds(shop) == [("mixed", 250, 50, 200), ("mixed", 250, 250, 0)] and failed_checks(shop) == []


def test_in_a_closed_shift_it_changes_no_cash_and_no_count(shop, till, kati):
    open_drawer(kati, reg(till), 1_000)
    by_card(kati, till)
    deliver(till)
    office_close(shop, 1_000)
    give_back(kati, till)
    deliver(till)
    assert waiting(shop) == [("refund", "shift_closed")]
    retry(shop, "refund")
    [d] = drawers(shop)
    assert (d.cash_refunds_cents, d.refund_count, d.expected_cents, d.variance_cents) == (0, 0, 1_000, 0)
    assert central(shop, Refund)[0].drawer_session_id == d.id and failed_checks(shop) == []


def test_the_day_report_shows_it_as_card(shop, till, kati):
    d = open_drawer(kati, reg(till), 1_000)["id"]
    by_card(kati, till)
    give_back(kati, till)
    assert close(kati, d, 1_000).status_code == 200
    deliver(till)
    [r] = central(shop, Refund)
    z = shop["w"].admin().post("/api/v1/admin/day-closures", {"location_id": shop["loc"], "business_date": r.business_date.isoformat()})
    assert z.status_code == 201, z.text
    [c] = central(shop, DayClosure)
    z = json.loads(c.report_json)
    assert (z["by_method"]["card"], z["refund_by_method"], z["net_cents"]) == (500, {"cash": 0, "card": 250, "transfer": 0}, 250)
    assert failed_checks(shop) == []


# --------------------------------------------------------- entries that are wrong


def rewrite(till, change):
    """Change the refund's entry on its way out; its own checksum stays right."""
    [row] = [x for x in till.rows(SyncOutbox) if x.entry_type == "refund"]
    p = json.loads(row.payload)
    change(p)
    with till.f.begin() as s:
        r = s.get(SyncOutbox, row.entry_id)
        r.payload = journal._canonical(p)
        r.payload_hash = journal._sha(r.payload)


def card(**kw):
    return lambda p: p["card"].update(kw)


def drop(p):
    del p["card"]


@pytest.mark.parametrize("change,reason", [
    (drop, "card_refund_not_described"),
    (lambda p: p.update(card=7), "invalid payload"),
    (card(amount_cents=249), "card_refund_mismatch"),
    (card(amount_cents=251), "card_refund_mismatch"),
    (card(amount_cents=0), "card_refund_mismatch"),
    (card(amount_cents=True), "invalid payload"),
    (card(amount_cents=-250), "invalid payload"),
    (card(payment_id=str(uuid.UUID(int=7))), "card_refund_mismatch"),
    (card(payment_id=None), "invalid payload"),
    (card(attempt_id="x"), "invalid payload"),
    (card(provider_ref="9" * 65), "invalid payload"),
    (lambda p: p["expect"].update(cash_paid_cents=250), "price_mismatch"),
])
def test_a_wrong_card_part_waits_and_leaves_nothing(shop, till, kati, change, reason):
    open_drawer(kati, reg(till), 1_000)
    by_card(kati, till)
    deliver(till)
    give_back(kati, till)
    rewrite(till, change)
    deliver(till)
    [(kind, why)] = waiting(shop)
    assert kind == "refund" and why.startswith(reason), why
    assert central(shop, Refund) == [] and central(shop, CardRefundAttempt) == []
    assert drawers(shop)[0].cash_refunds_cents == 0


def test_a_card_part_on_a_cash_sale_waits(shop, till, kati):
    open_drawer(kati, reg(till), 1_000)
    kati.sell(reg(till))
    give_back(kati, till)
    rewrite(till, lambda p: p.update(card={"amount_cents": 0}))
    deliver(till)
    assert waiting(shop) == [("refund", "card_refund_mismatch")] and central(shop, Refund) == []


def test_the_same_card_refund_is_not_taken_from_another_entry(shop, till, kati):
    open_drawer(kati, reg(till), 1_000)
    by_card(kati, till)
    give_back(kati, till)
    deliver(till)
    row = max(till.rows(SyncOutbox), key=lambda x: x.seq)
    last = max(central(shop, DeviceInbox), key=lambda x: x.seq)
    device = till.settings.edge_device_id
    forged = _wire(device, shop["w"].clock, json.loads(row.payload), seq=last.seq + 1, prev=last.entry_hash, kind="refund")
    out = shop["w"].c.post("/api/v1/sync/push", json={"device_id": device, "entries": [forged]},
                           headers={"X-Device-Token": till.token}).json()
    assert out["results"][0]["reason"].startswith("card_refund_duplicate"), out
    assert len(central(shop, Refund)) == 1


def test_it_waits_while_the_centre_itself_sends_money_to_the_card(shop, till, kati):
    open_drawer(kati, reg(till), 1_000)
    by_card(kati, till)
    deliver(till)
    give_back(kati, till)
    [sale], [pay] = central(shop, Sale), central(shop, Payment)
    now = shop["w"].clock()
    with shop["w"].app.state.session_factory.begin() as s:
        s.add(CardRefundAttempt(id=str(uuid.uuid4()), tenant_id="t-a", sale_id=sale.id, payment_id=pay.id, register_id=sale.register_id,
                                idempotency_key="centre-1", request_hash="0" * 64, amount_cents=250, status="unknown",
                                cashier_id="x", approved_by="x", approver_role="manager", created_at=now, updated_at=now))
    deliver(till)
    assert waiting(shop) == [("refund", "card_refund_open")] and central(shop, Refund) == []
    with shop["w"].app.state.session_factory.begin() as s:
        s.scalar(select(CardRefundAttempt)).status = "declined"
    retry(shop, "refund")
    assert refunds(shop) == [("card", 250, 250, 0)]
