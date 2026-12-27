"""Posted POS documents -> literal hand-checked ledgers -> existing readback."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from datetime import timedelta

import pytest
from sqlalchemy import select, text

from axar_pos import books_delivery, reconcile, worker
from axar_pos.books_mapping import AccountMap, CashCustodyMap, MappingError, _sale_tenders, freeze_pos
from axar_pos.books_readback import Candidate, Readback
from axar_pos.models import BooksDelivery, ExportQueue, Location, OutboxEvent, Register
from test_books_readback import LocalProvider
from test_e2e_chain_reconciliation import day  # noqa: F401
from test_invoice_credit import credit, transfer_sale
from test_payments import open_bill, pay


def source(app, document_id):
    with app.state.session_factory() as s:
        e = s.scalars(select(OutboxEvent).where(OutboxEvent.tenant_id == "t-a",
                                               OutboxEvent.aggregate_id == document_id,
                                               OutboxEvent.type.in_(("pos.sale.completed", "pos.refund.completed")))).one()
        return e.id, e.location_id


def accounts(location_id):
    return AccountMap("fake", "test-company", location_id, "LOCATION-A", "cash", "card-clearing",
                      "receivables", "sales-revenue", "cash-rounding", ((2400, "output-tax"), (900, "output-tax")))


def simple(journal):
    return Counter((line.account, line.debit_cents, line.credit_cents) for line in journal.lines)


def amounts(*rows):
    return Counter(rows)


def net(journals):
    result = Counter()
    for entry in journals:
        for line in entry.lines:
            result[line.account, line.dimensions] += line.debit_cents - line.credit_cents
    return {key: value for key, value in result.items() if value}


def test_bistro_journals_capture_money_not_guesswork(day, app, clock, tmp_path):
    factory = app.state.request_factory
    ids = [source(app, doc) for doc in (day["express"]["id"], day["table_sale"], day["transfer_sale"], day["refund"]["id"])]
    chart = accounts(ids[0][1])
    sale, mixed, transfer, refund = [freeze_pos(factory, "t-a", ev, chart) for ev, _ in ids]
    assert simple(sale) == amounts(("cash", 4220, 0), ("sales-revenue", 0, 3403), ("output-tax", 0, 817))
    assert simple(mixed) == amounts(("card-clearing", 1000, 0), ("cash", 2275, 0), ("cash-rounding", 1, 0),
                                    ("sales-revenue", 0, 2642), ("output-tax", 0, 634))
    assert simple(transfer) == amounts(("receivables", 1000, 0), ("sales-revenue", 0, 806), ("output-tax", 0, 194))
    assert transfer.lines[0].dimensions[0][0] == "invoice_id"  # not bank cash, even after match
    assert simple(refund) == amounts(("cash", 0, 1240), ("sales-revenue", 1000, 0), ("output-tax", 240, 0))
    assert all(sum(x.debit_cents for x in j.lines) == sum(x.credit_cents for x in j.lines)
               for j in (sale, mixed, transfer, refund))
    assert len({j.reference for j in (sale, mixed, transfer, refund)}) == 4

    path = tmp_path / "synthetic-accounting.db"
    with pytest.raises(TimeoutError):
        LocalProvider(path).write(mixed, lose_reply=True)
    for journal in (sale, transfer, refund):
        LocalProvider(path).write(journal)
    def lookup(provider, company, ref):
        assert (provider, company) == ("fake", "test-company")
        assert ref.startswith("AXAR:")
        return LocalProvider(path).read(), True
    for (ev, _), n in zip(ids, (2, 1, 3, 4), strict=True):
        assert books_delivery.recover(factory, "t-a", ev, lookup, now=clock()) == (
            Readback("verified", f"test-receipt-{n}"))
    assert len(LocalProvider(path).read()) == 4
    check = next(c for c in day["m"].get("/api/v1/admin/reconciliation").json()["checks"]
                 if c["check"] == "R8.books_export")
    assert check["status"] == "ok" and check["checked"] == 4


def test_partial_mixed_refunds_use_recorded_card_and_cash_and_cancel_exactly(a, app, settings, clock):
    a.open_drawer(5000)
    order = open_bill(a, [("KOHV", 2)])
    assert pay(a, order["id"], "card", 200, 500).status_code == 201
    sale = pay(a, order["id"], "cash", 300, 500, tendered_cents=300).json()["bill"]["sale_id"]
    m = a.as_role("manager")
    first = m.refund(sale, [(1, 1)])
    assert first.status_code == 201, first.text
    clock.at += timedelta(days=1)
    second = m.refund(sale, [(1, 1)])
    assert second.status_code == 201, second.text
    worker.run_once(app.state.request_factory, settings, "mapping")
    factory = app.state.request_factory
    sale_event, loc = source(app, sale)
    chart = accounts(loc)
    first_event, _ = source(app, first.json()["id"])
    second_event, _ = source(app, second.json()["id"])
    with pytest.raises(MappingError, match="original frozen sale"):
        freeze_pos(factory, "t-a", first_event, chart)
    booked = freeze_pos(factory, "t-a", sale_event, chart)
    with pytest.raises(MappingError, match="original frozen sale"):
        freeze_pos(factory, "t-a", first_event, replace(chart, company="different-company"))
    changed = replace(chart, cash="new-cash", revenue="new-revenue", vat_accounts=((2400, "new-vat"),),
                      rounding="new-rounding")
    p1, p2 = [freeze_pos(factory, "t-a", ev, changed) for ev in (first_event, second_event)]
    assert simple(p1) == amounts(("card-clearing", 0, 200), ("cash", 0, 50),
                                 ("sales-revenue", 201, 0), ("output-tax", 49, 0))
    assert simple(p2) == amounts(("cash", 0, 250), ("sales-revenue", 202, 0), ("output-tax", 48, 0))
    assert p1.business_date == booked.business_date
    assert p2.business_date == booked.business_date + timedelta(days=1)
    assert net([booked, p1, p2]) == {}


def test_transfer_credit_reverses_the_exact_receivable_not_cash(a, app, settings):
    a.open_drawer()
    _, sale = transfer_sale(a)
    response = credit(a, sale, [(1, 4)])
    assert response.status_code == 201, response.text
    worker.run_once(app.state.request_factory, settings, "mapping")
    ev, loc = source(app, sale)
    j = freeze_pos(app.state.request_factory, "t-a", ev, accounts(loc))
    reverses = freeze_pos(app.state.request_factory, "t-a", source(app, response.json()["id"])[0], accounts(loc))
    assert simple(reverses) == amounts(("receivables", 0, 1000), ("sales-revenue", 806, 0), ("output-tax", 194, 0))
    assert reverses.lines[0].dimensions == j.lines[0].dimensions
    assert net([j, reverses]) == {}


def test_rounding_both_ways_and_historical_rate_dimensions(a, app, settings):
    a.open_drawer()
    sold = a.sell([("SAI", 2), ("RAAMAT", 1)], 3000)
    assert sold.status_code == 201, sold.text
    # 3.98 + 15.99 = 19.97; the configured cash rounding pays 19.95.
    assert sold.json()["cash_due_cents"] == 1995
    refund = a.as_role("manager").refund(sold.json()["id"], [(1, 2), (2, 1)])
    assert refund.status_code == 201, refund.text
    worker.run_once(app.state.request_factory, settings, "mapping")
    ev, loc = source(app, sold.json()["id"])
    j = freeze_pos(app.state.request_factory, "t-a", ev, accounts(loc))
    assert simple(j) == amounts(("cash", 1995, 0), ("cash-rounding", 2, 0),
                                # VAT is rounded from the full €3.98 line, not two unit VAT amounts.
                                ("sales-revenue", 0, 321), ("output-tax", 0, 77),
                                ("sales-revenue", 0, 1467), ("output-tax", 0, 132))
    assert {line.dimensions for line in j.lines if line.account == "output-tax"} == {
        (("vat_rate_bp", "900"),), (("vat_rate_bp", "2400"),)}
    r = freeze_pos(app.state.request_factory, "t-a", source(app, refund.json()["id"])[0], accounts(loc))
    assert ("cash-rounding", 0, 2) in simple(r)
    assert net([j, r]) == {}


def test_two_workers_freeze_once_and_missing_mapping_is_held(a, app, settings):
    a.open_drawer()
    sale = a.sell([("SAI", 1)], 500).json()
    worker.run_once(app.state.request_factory, settings, "mapping")
    ev, loc = source(app, sale["id"])
    factory, chart = app.state.request_factory, accounts(loc)
    with pytest.raises(MappingError, match="account mapping"):
        freeze_pos(factory, "t-a", ev, replace(chart, vat_accounts=()))
    for tenant, m in (("t-b", chart), ("t-a", replace(chart, location_id=loc+1))):
        with pytest.raises(MappingError, match="outlet"):
            freeze_pos(factory, tenant, ev, m)
    with app.state.session_factory() as s:
        assert s.scalars(select(BooksDelivery)).all() == []
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(lambda _: freeze_pos(factory, "t-a", ev, chart), range(4)))
    assert rows == [rows[0]] * 4
    assert ("cash-rounding", 0, 1) in simple(rows[0])
    with app.state.session_factory() as s:
        assert len(s.scalars(select(BooksDelivery)).all()) == 1
        assert s.scalars(select(ExportQueue.status)).one() == "pending"


def _other_drawer(a, app):
    with app.state.session_factory.begin() as s:
        location = Location(tenant_id="t-a", code="B", name="Second synthetic outlet")
        s.add(location); s.flush()
        s.add(Register(tenant_id="t-a", location_id=location.id, code="R3", name="Other drawer"))
        location_id = location.id
    drawer = a.open_drawer(register="R3")
    return CashCustodyMap("fake", "test-company", location_id, "LOCATION-B", "cash-B", "rounding-B"), drawer


def test_cross_outlet_refund_books_revenue_at_sale_and_cash_at_historical_drawer(a, app, settings, clock):
    a.open_drawer(register="R1")
    payout, drawer = _other_drawer(a, app)
    sale = a.sell([("SAI", 1)], 200).json()
    refund = a.as_role("manager").refund(sale["id"], [(1, 1)], register="R3")
    assert refund.status_code == 201, refund.text
    assert (refund.json()["total_cents"], refund.json()["cash_paid_cents"]) == (199, 200)
    worker.run_once(app.state.request_factory, settings, "mapping")
    ev, loc = source(app, sale["id"])
    chart = accounts(loc)
    f = app.state.request_factory
    freeze_pos(f, "t-a", ev, chart)
    refund_event, event_location = source(app, refund.json()["id"])
    assert event_location == loc  # refund envelope still identifies the original sale outlet.
    for bad in (None, replace(payout, location_id=loc), replace(payout, company="different-company"),
                replace(payout, provider="different-provider"), replace(payout, outlet=chart.outlet)):
        with pytest.raises(MappingError, match="cross-location refund"):
            freeze_pos(f, "t-a", refund_event, chart, payout=bad)
    with app.state.session_factory.begin() as s:
        assert len(s.scalars(select(BooksDelivery)).all()) == 1
        # Simulate later register reassignment. The historic opening, not the
        # register's current location, supplies evidence of the cash outlet.
        s.execute(text("UPDATE registers SET location_id=:loc WHERE tenant_id='t-a' AND code='R3'"), {"loc":loc})

    credit_note = freeze_pos(f, "t-a", refund_event, chart, payout=payout)
    assert credit_note.outlet == "LOCATION-A"
    assert simple(credit_note) == amounts(("cash-B", 0, 200), ("rounding-B", 1, 0),
                                         ("sales-revenue", 160, 0), ("output-tax", 39, 0))
    assert {line.account: dict(line.dimensions)["outlet"] for line in credit_note.lines} == {
        "cash-B": "LOCATION-B", "rounding-B": "LOCATION-B", "sales-revenue": "LOCATION-A",
        "output-tax": "LOCATION-A",
    }
    assert freeze_pos(f, "t-a", refund_event, chart, payout=payout) == credit_note
    with pytest.raises(ValueError, match="already frozen"):
        freeze_pos(f, "t-a", refund_event, chart, payout=replace(payout, cash="cash-B-new"))

    wrong = replace(credit_note, lines=tuple(
        replace(line, dimensions=(("outlet", "LOCATION-A"),)) if line.account == "cash-B" else line
        for line in credit_note.lines))
    assert books_delivery.recover(f, "t-a", refund_event, lambda *_: ([Candidate("cr-B", wrong)], True),
                                  now=clock()) == Readback("unknown")
    assert books_delivery.recover(f, "t-a", refund_event, lambda *_: ([Candidate("cr-B", credit_note)], True),
                                  now=clock()) == Readback("verified", "cr-B")
    with app.state.session_factory() as s:
        proof = s.scalars(select(BooksDelivery).where(BooksDelivery.receipt_id == "cr-B")).one()
        frozen = json.loads(proof.journal)["pos_mapping"]["cash_custody"]
        assert frozen["drawer_id"] == drawer["id"]
        assert s.get(OutboxEvent, frozen["opened_event_id"]).location_id == payout.location_id


def test_mixed_cross_outlet_refund_changes_only_the_cash_outlet(a, app, settings):
    a.open_drawer()
    payout, _ = _other_drawer(a, app)
    order = open_bill(a, [("KOHV", 2)])
    assert pay(a, order["id"], "card", 200, 500).status_code == 201
    sale = pay(a, order["id"], "cash", 300, 500, tendered_cents=300).json()["bill"]["sale_id"]
    refund = a.as_role("manager").refund(sale, [(1, 1)], register="R3")
    assert refund.status_code == 201, refund.text
    worker.run_once(app.state.request_factory, settings, "mapping")
    ev, loc = source(app, sale)
    chart = accounts(loc)
    f = app.state.request_factory
    freeze_pos(f, "t-a", ev, chart)
    r = freeze_pos(f, "t-a", source(app, refund.json()["id"])[0], chart, payout=payout)
    assert simple(r) == amounts(("card-clearing", 0, 200), ("cash-B", 0, 50),
                               ("sales-revenue", 201, 0), ("output-tax", 49, 0))
    assert {line.account: dict(line.dimensions)["outlet"] for line in r.lines} == {
        "cash-B": "LOCATION-B", "card-clearing": "LOCATION-A", "sales-revenue": "LOCATION-A",
        "output-tax": "LOCATION-A",
    }


def test_missing_historical_drawer_outlet_cannot_be_inferred(a, app, settings):
    a.open_drawer()
    payout, drawer = _other_drawer(a, app)
    sale = a.sell([("KOHV", 1)], 250).json()
    refund = a.as_role("manager").refund(sale["id"], [(1, 1)], register="R3")
    assert refund.status_code == 201, refund.text
    worker.run_once(app.state.request_factory, settings, "mapping")
    ev, loc = source(app, sale["id"])
    chart = accounts(loc)
    f = app.state.request_factory
    freeze_pos(f, "t-a", ev, chart)
    with app.state.session_factory.begin() as s:
        s.execute(text("""UPDATE outbox_events SET location_id=NULL
                        WHERE tenant_id='t-a' AND type='drawer.opened' AND aggregate_id=:drawer"""),
                  {"drawer": str(drawer["id"])})
    with pytest.raises(MappingError, match="drawer outlet is not proven"):
        freeze_pos(f, "t-a", source(app, refund.json()["id"])[0], chart, payout=payout)
    with app.state.session_factory() as s:
        assert len(s.scalars(select(BooksDelivery)).all()) == 1
        assert reconcile._books_export(s, "t-a").pending[0]["export_rows_not_acknowledged"] == 2


@pytest.mark.parametrize("bad", [{"status": "pending"}, {"status": "unknown"}, {"amount_cents": True},
                                 {"rounding_cents": 1}, {"invoice_id": "unrelated-invoice"}])
def test_unproven_card_tender_is_not_a_posting(bad):
    leg = {"payment_id": "card", "method": "card", "status": "captured", "amount_cents": 1000,
           "rounding_cents": 0, "invoice_id": None} | bad
    with pytest.raises(MappingError):
        _sale_tenders({"payment_method": "card", "tenders": [leg]}, 2)


def test_hash_consistent_but_incorrect_tax_split_is_not_prepared(a, app, settings):
    from hashlib import sha256
    import json
    from sqlalchemy import text

    a.open_drawer()
    sale = a.sell([("KOHV", 1)], 500).json()
    worker.run_once(app.state.request_factory, settings, "mapping")
    ev, loc = source(app, sale["id"])
    with app.state.session_factory.begin() as s:
        row = s.scalars(select(ExportQueue).where(ExportQueue.event_id == ev)).one()
        payload = json.loads(row.payload)
        # Gross and cash stay correct and the proposed journal would balance.
        # Both event copies can match and still disagree with the sale's recorded tax.
        payload["vat_cents"] -= 1
        payload["net_cents"] += 1
        payload["lines"][0]["vat_cents"] -= 1
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        params = {"p": raw, "h": sha256(raw.encode()).hexdigest(), "id": ev}
        s.execute(text("UPDATE export_queue SET payload=:p, payload_hash=:h WHERE event_id=:id"), params)
        s.execute(text("UPDATE outbox_events SET payload=:p, payload_hash=:h WHERE id=:id"), params)
    with pytest.raises(MappingError, match="recorded sale"):
        freeze_pos(app.state.request_factory, "t-a", ev, accounts(loc))
    with app.state.session_factory() as s:
        assert s.scalars(select(BooksDelivery)).all() == []
        assert s.scalars(select(ExportQueue.status)).one() == "pending"


def test_three_partial_cash_refunds_reverse_original_rounding_cent_for_cent(a, app, settings):
    a.open_drawer(5000)
    response = a.sell([("SAI", 7)], 2000)
    assert response.status_code == 201, response.text
    sale = response.json()
    m = a.as_role("manager")
    refunds = [m.refund(sale["id"], [(1, n)]) for n in (2, 3, 2)]
    assert [r.status_code for r in refunds] == [201, 201, 201]
    worker.run_once(app.state.request_factory, settings, "mapping")
    ev, loc = source(app, sale["id"])
    f, chart = app.state.request_factory, accounts(loc)
    original = freeze_pos(f, "t-a", ev, chart)
    returns = [freeze_pos(f, "t-a", source(app, r.json()["id"])[0], replace(chart, rounding="changed-rounding"))
               for r in refunds]
    assert simple(original) == amounts(("cash", 1395, 0), ("cash-rounding", 0, 2),
                                       ("sales-revenue", 0, 1123), ("output-tax", 0, 270))
    assert [simple(j) for j in returns] == [
        amounts(("cash", 0, 400), ("cash-rounding", 2, 0), ("sales-revenue", 321, 0), ("output-tax", 77, 0)),
        amounts(("cash", 0, 595), ("cash-rounding", 0, 2), ("sales-revenue", 481, 0), ("output-tax", 116, 0)),
        amounts(("cash", 0, 400), ("cash-rounding", 2, 0), ("sales-revenue", 321, 0), ("output-tax", 77, 0)),
    ]
    assert net([original, *returns]) == {}
