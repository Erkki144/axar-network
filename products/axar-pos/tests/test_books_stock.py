"""Financial stock proof from real POS/API operations on synthetic goods."""
from collections import Counter
import uuid

import pytest
from sqlalchemy import select, text

from axar_pos import worker
from axar_pos.books_mapping import MappingError
from axar_pos.books_stock import StockAccounts, journal_lines, prove_stock
from axar_pos.models import OutboxEvent, StockMovement, BooksDelivery
from test_books_mapping import source
from test_late_invoice_refund import k, doc, sell, stock, effects, PCS, NOTE, INVOICE  # noqa: F401
from test_restock_cumulative import setup
from test_e2e_chain_reconciliation import day  # noqa: F401


def proof(app, doc_id, tenant="t-a"):
    return prove_stock(app.state.request_factory, tenant, source(app, doc_id)[0])


def refund(k, sale, qty, disposition="restock"):
    r = k["m"].post(f"/api/v1/sales/{sale}/refunds", {
        "register_id": k["a"].register_id(), "reason": "synthetic",
        "lines": [{"line_no": 1, "quantity": qty, "disposition": disposition,
                   **({"waste_reason": "katki"} if disposition == "waste" else {})}]},
        headers={"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text
    worker.run_once(k["app"].state.request_factory, k["settings"], "proof")
    return r.json()["id"]


def net(lines):
    sums = Counter()
    for line in lines:
        sums[line.account] += line.debit_cents - line.credit_cents
    return dict(sums)


def test_late_cost_stays_distinct_from_historical_sale(k):
    app = k["app"]
    note = doc(k, "SL-1", 10 * PCS, NOTE)
    sale = sell(k, 10)
    original = proof(app, sale)
    charts = (StockAccounts(k["wh"], "stock", "cogs"),)
    assert original.cogs_cents == 1000
    assert net(journal_lines(original, charts)) == {"stock": -1000, "cogs": 1000}
    inv = doc(k, "ARVE-1", 10 * PCS, INVOICE, "invoice", note)
    assert effects(k, inv) == ((0, 1000, 0), 2000)
    assert proof(app, sale) == original
    returned = refund(k, sale, 10)
    restored = proof(app, returned)
    assert [(r.kind, r.value_cents) for r in restored.rows] == [
        ("refund_restock", 1000), ("refund_late_cost", 1000)]
    assert net(journal_lines(restored, charts)) == {"stock": 2000, "cogs": -2000}
    assert stock(k) == (10, 2000)
    assert effects(k, inv)[1] == 0
    worker.run_once(app.state.request_factory, k["settings"], "proof")
    assert proof(app, returned) == restored
    with app.state.session_factory() as s:
        assert s.scalars(select(BooksDelivery)).all() == []


@pytest.mark.parametrize("disposition", ["none", "waste"])
def test_money_back_without_stock_does_not_reverse_cost(k, disposition):
    doc(k, "SL-1", 10 * PCS, NOTE)
    sale = sell(k, 1)
    ret = refund(k, sale, 1, disposition)
    p = proof(k["app"], ret)
    assert p.rows == () and p.cogs_cents == 0 and journal_lines(p, ()) == ()
    assert stock(k) == (9, 900)


def test_partial_restock_rounds_exactly(a, app, settings):
    t = setup(a, app, settings, units=3, net=1000)
    out = proof(app, t["sale"])
    returns = [proof(app, refund(t, t["sale"], 1)) for _ in range(3)]
    assert [r.cogs_cents for r in returns] == [-333, -334, -333]
    assert out.cogs_cents + sum(r.cogs_cents for r in returns) == 0
    with pytest.raises(MappingError, match="warehouse"):
        journal_lines(out, ())
    acct = StockAccounts(out.rows[0].warehouse_id, "stock", "stock")
    with pytest.raises(MappingError, match="warehouse"):
        journal_lines(out, (acct,))


def test_queue_alone_does_not_prove_stock(k):
    doc(k, "SL-1", 10 * PCS, NOTE)
    # Stage the actual accounting consumer without running stock.
    sale = k["a"].sell([("COLA", 1)], 250).json()["id"]
    from axar_pos.events import run_consumer
    run_consumer(k["app"].state.request_factory, "books.export", "t-a", worker="proof", now=k["settings"].clock())
    def trace():
        return k["m"].get(f"/api/v1/admin/trace/sales/{sale}").json()["stock_cost_evidence"]
    assert trace() == [{"document_id": sale, "type": "pos.sale.completed", "status": "pending", "cogs_cents": None}]
    with pytest.raises(MappingError, match="not committed"):
        proof(k["app"], sale)
    worker.run_once(k["app"].state.request_factory, k["settings"], "proof")
    assert proof(k["app"], sale).cogs_cents == 100
    assert trace()[0]["status"] == "verified_movements" and trace()[0]["cogs_cents"] == 100
    with pytest.raises(MappingError, match="export"):
        proof(k["app"], sale, tenant="t-b")


def test_stock_without_the_export_row_is_pending_not_an_alarm(k):
    """F60: two workers handle one sale. Stock first, export a moment later: nothing is wrong yet."""
    from axar_pos.events import run_consumer
    doc(k, "SL-1", 10 * PCS, NOTE)
    sale = k["a"].sell([("COLA", 1)], 250).json()["id"]
    run_consumer(k["app"].state.request_factory, "stock.consume", "t-a", worker="proof", now=k["settings"].clock())

    def status():
        return k["m"].get(f"/api/v1/admin/trace/sales/{sale}").json()["stock_cost_evidence"][0]["status"]
    assert status() == "pending"
    worker.run_once(k["app"].state.request_factory, k["settings"], "proof")
    assert status() == "verified_movements"
    with k["app"].state.session_factory.begin() as s:       # processed, but its row is gone: that IS an alarm
        s.execute(text("DELETE FROM export_queue"))
    assert status() == "held"


@pytest.mark.parametrize("sql", [
    "UPDATE stock_movements SET qty_micro=qty_micro-1 WHERE kind='sale_consumption'",
    "UPDATE stock_movements SET cogs_cents=cogs_cents+1 WHERE kind='sale_consumption'",
    "UPDATE stock_movements SET negative_stock=true WHERE kind='sale_consumption'",
])
def test_corrupt_movement_fails_closed(k, sql):
    doc(k, "SL-1", 10 * PCS, NOTE)
    sale = sell(k, 1)
    app = k["app"]
    with app.state.session_factory.begin() as s:
        s.execute(text(sql))
    with pytest.raises(MappingError):
        proof(app, sale)
    trace = k["m"].get(f"/api/v1/admin/trace/sales/{sale}").json()["stock_cost_evidence"]
    assert trace[0]["status"] == "held" and trace[0]["cogs_cents"] is None


def test_restaurant_day_receipt_to_cost(day, app):
    # The fixture runs actual sale/pay/refund/stock worker calls.
    for sale, cents in [(day["express"]["id"], 300), (day["table_sale"], 600), (day["transfer_sale"], 0)]:
        p = proof(app, sale)
        assert p.cogs_cents == cents
        if not cents:
            assert p.rows == () and journal_lines(p, ()) == ()
            continue
        charts = tuple(StockAccounts(w, "stock", "cogs") for w in {r.warehouse_id for r in p.rows})
        assert net(journal_lines(p, charts)) == {"stock": -p.cogs_cents, "cogs": p.cogs_cents}
    p = proof(app, day["refund"]["id"])
    assert p.rows == ()  # prepared soup was not put back

def test_negative_stock_is_not_a_proven_zero_cost(k):
    sale = sell(k, 1)
    with pytest.raises(MappingError, match="unproven inventory cost"):
        proof(k["app"], sale)


def test_cheaper_late_invoice_is_a_signed_refund_adjustment(k):
    app = k["app"]
    note = doc(k, "SL-1", 10 * PCS, NOTE)
    sale = sell(k, 10)
    invoice = doc(k, "ARVE-1", 10 * PCS, 800, "invoice", note)
    assert effects(k, invoice) == ((0, -200, 0), 800)
    ret = refund(k, sale, 10)
    p = proof(app, ret)
    assert [(r.kind, r.value_cents) for r in p.rows] == [
        ("refund_restock", 1000), ("refund_late_cost", -200)]
    assert p.cogs_cents == -800 and stock(k) == (10, 800)


def test_missing_restock_evidence_is_not_a_financial_zero(k):
    doc(k, "SL-1", 10 * PCS, NOTE)
    sale = sell(k, 1)
    ret = refund(k, sale, 1)
    with k["app"].state.session_factory.begin() as s:
        s.execute(text("DELETE FROM stock_movements WHERE kind='refund_restock'"))
    with pytest.raises(MappingError, match="missing or duplicate"):
        proof(k["app"], ret)


def test_cross_outlet_refund_restocks_original_warehouse(k):
    from axar_pos.models import Location, Register
    app, a = k["app"], k["a"]
    doc(k, "SL-1", 10 * PCS, NOTE)
    sale = sell(k, 1)
    original = proof(app, sale)
    with app.state.session_factory.begin() as s:
        b = Location(tenant_id="t-a", code="B", name="Second synthetic outlet")
        s.add(b)
        s.flush()
        s.add(Register(tenant_id="t-a", location_id=b.id, code="R3", name="Other drawer"))
    a.open_drawer(1000, "R3")
    r = k["m"].post(f"/api/v1/sales/{sale}/refunds", {
        "register_id": a.register_id("R3"), "reason": "synthetic",
        "lines": [{"line_no": 1, "quantity": 1, "disposition": "restock"}]},
        headers={"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text
    worker.run_once(app.state.request_factory, k["settings"], "proof")
    p = proof(app, r.json()["id"])
    assert p.location_id == original.location_id
    assert [(r.warehouse_id, r.cogs_cents) for r in p.rows] == [(k["wh"], -100)]


def test_bad_previous_restock_does_not_inflate_current_proof(a, app, settings):
    t = setup(a, app, settings, units=3, net=1000)
    first, second = [refund(t, t["sale"], 1) for _ in range(2)]
    with app.state.session_factory.begin() as s:
        # Keep each row balanced and the two-row cumulative total unchanged,
        # but move one cent to the wrong accounting period.
        s.execute(text("UPDATE stock_movements SET value_cents=value_cents+1, cogs_cents=cogs_cents-1 "
                       "WHERE ref_id=:r AND kind='refund_restock'"), {"r": first})
        s.execute(text("UPDATE stock_movements SET value_cents=value_cents-1, cogs_cents=cogs_cents+1 "
                       "WHERE ref_id=:r AND kind='refund_restock'"), {"r": second})
    with pytest.raises(MappingError, match="prior restock cumulative"):
        proof(app, second)
