"""Cross-register consistency check and document trace (#60).

Read-only. ``check(s, tenant_id)`` recomputes every register from the
registers it is derived from and reports each invariant as a finding:

    ok       the invariant holds
    warning  not wrong, but not finished yet (e.g. a consumer still has
             events to process, a register series has a configured jump)
    fail     the registers disagree: someone must investigate

``trace_sale`` follows one sale through every register it touched: order,
kitchen tickets, payments, receivable, refunds, outbox events, which
consumers applied them, stock movements, the accounting export queue and the
device journal / sync inbox. It is the "where did this sale go" answer.

Nothing here writes. Every query is filtered by ``tenant_id`` (and RLS
applies on PostgreSQL on top of that).
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Container
from datetime import datetime, timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from . import events, inventory, services, sync
from .stock_refs import decode_component, plan_modes, StockReferenceError
from .consumers import BOOKS_EVENTS
from .models import (
    QTY_SCALE,
    BankLineDecision,
    BankTransaction,
    CustomerInvoice,
    DeadLetter,
    DeviceInbox,
    DeviceJournalEntry,
    DrawerCashMovement,
    DrawerSession,
    EventConsumer,
    BooksDelivery,
    CardRefundAttempt,
    ExportQueue,
    InboxEntry,
    Item,
    KitchenTicket,
    KitchenTicketLine,
    LateCostShare,
    MockTerminalRefund,
    Order,
    OrderLine,
    OutboxEvent,
    Payment,
    Product,
    Refund,
    RefundAllocation,
    RefundLine,
    Register,
    Sale,
    ProductStockSetting,
    SaleConsumptionPlan,
    SalesWarehouseSetting,
    SaleLine,
    SaleRefundState,
    StockMovement,
    StockTransferBatch, StockTransferIntent,
    Supplier,
    SupplierDocument,
    Warehouse,
)

SETTLING = ("captured", "pending")   # payment states that count towards a bill
MAX_EXAMPLES = 20                    # problems listed per finding (the count is always exact)


class _Finding:
    def __init__(self, check: str, title: str):
        self.check, self.title = check, title
        self.problems: list[dict] = []
        self.pending: list[dict] = []
        self.checked = 0

    def fail(self, **detail) -> None:
        self.problems.append(detail)

    def wait(self, **detail) -> None:
        self.pending.append(detail)

    def out(self) -> dict:
        status = "fail" if self.problems else ("warning" if self.pending else "ok")
        return {"check": self.check, "title": self.title, "status": status, "checked": self.checked,
                "problem_count": len(self.problems), "problems": self.problems[:MAX_EXAMPLES],
                "pending_count": len(self.pending), "pending": self.pending[:MAX_EXAMPLES]}


def check(s: Session, tenant_id: str) -> dict:
    """Run every invariant for one tenant. ``ok`` is False if any check fails."""
    findings = [rule(s, tenant_id) for rule in RULES]
    out = [f.out() for f in findings]
    return {"tenant_id": tenant_id, "ok": all(f["status"] != "fail" for f in out),
            "complete": all(f["status"] == "ok" for f in out),
            "summary": dict(Counter(f["status"] for f in out)), "checks": out}


# --------------------------------------------------------------------- money


def _drawers(s: Session, tenant_id: str) -> _Finding:
    """R1: each drawer's running totals equal the immutable sales/payments and
    refunds ledgers; a closed drawer's expected cash = float + in - out."""
    f = _Finding("R1.drawer_cash", "Kassasahtli jooksev summa = müügi-, tagastus- ja sularahaliikumiste register")
    for d in s.scalars(select(DrawerSession).where(DrawerSession.tenant_id == tenant_id).order_by(DrawerSession.id)):
        f.checked += 1
        sales = services.ledger_cash_sales(s, tenant_id, d.id)
        refunds = services.ledger_cash_refunds(s, tenant_id, d.id)
        if sales != (d.cash_sales_cents, d.sale_count):
            f.fail(drawer_id=d.id, register_id=d.register_id, what="cash in",
                   running=[d.cash_sales_cents, d.sale_count], ledger=list(sales))
        if refunds != (d.cash_refunds_cents, d.refund_count):
            f.fail(drawer_id=d.id, register_id=d.register_id, what="cash out",
                   running=[d.cash_refunds_cents, d.refund_count], ledger=list(refunds))
        # #68: non-sale cash (safe drop, float top-up) is its own append-only ledger.
        moved = dict(s.execute(
            select(DrawerCashMovement.direction, func.coalesce(func.sum(DrawerCashMovement.amount_cents), 0))
            .where(DrawerCashMovement.tenant_id == tenant_id, DrawerCashMovement.drawer_session_id == d.id)
            .group_by(DrawerCashMovement.direction)).all())
        cash_in, cash_out = int(moved.get("in", 0)), int(moved.get("out", 0))
        if cash_in != d.cash_in_cents:
            f.fail(drawer_id=d.id, register_id=d.register_id, what="cash in (non-sale)",
                   running=d.cash_in_cents, ledger=cash_in)
        if cash_out != d.cash_out_cents:
            f.fail(drawer_id=d.id, register_id=d.register_id, what="cash out (non-sale)",
                   running=d.cash_out_cents, ledger=cash_out)
        if d.status == "closed":
            expected = d.opening_float_cents + sales[0] - refunds[0] + cash_in - cash_out
            if d.expected_cents != expected or d.variance_cents != (d.counted_cents or 0) - expected:
                f.fail(drawer_id=d.id, what="closing", expected_cents=d.expected_cents, recomputed_cents=expected,
                       variance_cents=d.variance_cents)
    return f


def _sale_totals(s: Session, tenant_id: str) -> _Finding:
    """R2: a sale's totals equal the sum of its immutable lines."""
    f = _Finding("R2.sale_totals", "Müügi kogusumma = ridade summa (neto + km)")
    sums = {sid: (int(g), int(v), int(n), int(c)) for sid, g, v, n, c in s.execute(
        select(SaleLine.sale_id, func.sum(SaleLine.gross_cents), func.sum(SaleLine.vat_cents),
               func.sum(SaleLine.net_cents), func.count(SaleLine.id))
        .where(SaleLine.tenant_id == tenant_id).group_by(SaleLine.sale_id))}
    for sale in s.scalars(select(Sale).where(Sale.tenant_id == tenant_id)):
        f.checked += 1
        g, v, n, c = sums.get(sale.id, (0, 0, 0, 0))
        if c == 0 or (g, v, n) != (sale.total_cents, sale.vat_cents, sale.net_cents) \
                or sale.net_cents + sale.vat_cents != sale.total_cents:
            f.fail(sale_id=sale.id, sale=[sale.total_cents, sale.vat_cents, sale.net_cents], lines=[g, v, n],
                   line_count=c)
    # owner 07.12: a line's gross is its base minus exactly its (half-up) discount
    for sid, no, unit, qty, pct, off, gross, combo in s.execute(
            select(SaleLine.sale_id, SaleLine.line_no, SaleLine.unit_price_cents, SaleLine.quantity,
                   SaleLine.discount_pct, SaleLine.discount_cents, SaleLine.gross_cents, SaleLine.combo_off_cents)
            .where(SaleLine.tenant_id == tenant_id)):
        base = int(unit) * int(qty)
        if int(off or 0) != (services.discount_cents(base, pct) if combo is None else combo * int(qty)) or combo is not None and pct or int(gross) != base - int(off or 0):
            f.fail(sale_id=sid, line_no=no, base_cents=base, discount_pct=pct, discount_cents=off,
                   gross_cents=gross, reason="line gross is not unit × qty − discount")
    return f


def _tenders(s: Session, tenant_id: str) -> _Finding:
    """R3: what was paid covers the sale exactly. Bill sales: the settling
    payments add up to the total. Cash sales: due = total + rounding and
    tendered - change = due."""
    f = _Finding("R3.tenders", "Makseviisid katavad müügi täpselt")
    paid = defaultdict(int)
    for sid, amount in s.execute(select(Payment.sale_id, Payment.amount_cents).where(
            Payment.tenant_id == tenant_id, Payment.sale_id.is_not(None), Payment.status.in_(SETTLING))):
        paid[sid] += int(amount)
    for sale in s.scalars(select(Sale).where(Sale.tenant_id == tenant_id)):
        f.checked += 1
        if sale.id in paid:
            if paid[sale.id] != sale.total_cents:
                f.fail(sale_id=sale.id, kind="bill", total_cents=sale.total_cents, payments_cents=paid[sale.id])
        elif sale.payment_method == "cash":
            if sale.cash_due_cents != sale.total_cents + sale.cash_rounding_cents \
                    or sale.tendered_cents - sale.change_cents != sale.cash_due_cents:
                f.fail(sale_id=sale.id, kind="cash", total_cents=sale.total_cents,
                       due_cents=sale.cash_due_cents, tendered_cents=sale.tendered_cents,
                       change_cents=sale.change_cents)
        else:
            f.fail(sale_id=sale.id, kind=sale.payment_method, reason="non-cash sale without settling payments")
    return f


def _refunds(s: Session, tenant_id: str) -> _Finding:
    """R4: refunds never exceed the sale, line by line, and the per-sale and
    per-line counters equal the immutable refund ledger."""
    f = _Finding("R4.refunds", "Tagastused ≤ müük; loendurid = tagastusregister")
    rl = defaultdict(lambda: [0, 0])
    for line_id, q, g in s.execute(select(RefundLine.sale_line_id, RefundLine.quantity, RefundLine.gross_cents)
                                   .where(RefundLine.tenant_id == tenant_id)):
        rl[line_id][0] += int(q)
        rl[line_id][1] += int(g)
    for a in s.scalars(select(RefundAllocation).where(RefundAllocation.tenant_id == tenant_id)):
        f.checked += 1
        q, g = rl.get(a.sale_line_id, (0, 0))
        if (a.refunded_quantity, a.refunded_gross_cents) != (q, g) or q > a.original_quantity:
            f.fail(sale_line_id=a.sale_line_id, sold=a.original_quantity, counter=[a.refunded_quantity,
                   a.refunded_gross_cents], ledger=[q, g])
    per_sale = defaultdict(lambda: [0, 0])
    for sid, total, cash in s.execute(select(Refund.original_sale_id, Refund.total_cents, Refund.cash_paid_cents)
                                      .where(Refund.tenant_id == tenant_id)):
        per_sale[sid][0] += int(total)
        per_sale[sid][1] += int(cash)
    totals = dict(s.execute(select(Sale.id, Sale.total_cents).where(Sale.tenant_id == tenant_id)).all())
    for st in s.scalars(select(SaleRefundState).where(SaleRefundState.tenant_id == tenant_id)):
        g, cash = per_sale.get(st.sale_id, (0, 0))
        if (st.refunded_gross_cents, st.refunded_cash_cents) != (g, cash) or g > totals.get(st.sale_id, 0):
            f.fail(sale_id=st.sale_id, sale_total=totals.get(st.sale_id), counter=[st.refunded_gross_cents,
                   st.refunded_cash_cents], ledger=[g, cash])
    _card_refunds(s, tenant_id, f)
    return f


def _card_refunds(s: Session, tenant_id: str, f: _Finding) -> None:
    """#48 slice 2: every card refund booked = one finished terminal attempt of
    the same amount; money the (simulated) provider sent back is booked. An
    approval the POS has not booked is a fault; a lost answer is pending until
    the same request is retried."""
    attempts = list(s.scalars(select(CardRefundAttempt).where(CardRefundAttempt.tenant_id == tenant_id)))
    by_refund = defaultdict(list)
    for att in attempts:
        f.checked += 1
        if att.status == "done":
            by_refund[att.refund_id].append(att)
        elif att.status == "approved":
            f.fail(card_refund_attempt=att.id, sale_id=att.sale_id, amount_cents=att.amount_cents,
                   reason="card refunded by the terminal but not booked; retry the refund with the same key")
        elif att.status in ("sending", "unknown"):
            f.wait(card_refund_attempt=att.id, sale_id=att.sale_id, amount_cents=att.amount_cents,
                   reason="terminal answer not known yet; retry the refund with the same key")
    for rf in s.scalars(select(Refund).where(Refund.tenant_id == tenant_id, Refund.card_refund_cents > 0)):
        f.checked += 1
        done = by_refund.pop(rf.id, [])
        if len(done) != 1 or done[0].amount_cents != rf.card_refund_cents \
                or (rf.payment_method == "card" and (rf.cash_paid_cents != 0 or rf.card_refund_cents != rf.total_cents)):
            f.fail(refund_id=rf.id, total_cents=rf.total_cents, cash_paid_cents=rf.cash_paid_cents,
                   card_refund_cents=rf.card_refund_cents,
                   attempts=[(a.id, a.amount_cents) for a in done], reason="card refund without one matching "
                   "terminal refund")
    for refund_id, atts in by_refund.items():
        f.fail(refund_id=refund_id, attempts=[a.id for a in atts], reason="finished card refund attempt "
               "without a card refund")
    status = {a.id: a.status for a in attempts}
    for pr in s.scalars(select(MockTerminalRefund).where(MockTerminalRefund.tenant_id == tenant_id,
                                                         MockTerminalRefund.result == "approved")):
        f.checked += 1
        if status.get(pr.refund_id) not in ("done", "approved", "sending", "unknown"):
            f.fail(provider_refund=pr.refund_id, amount_cents=pr.amount_cents,
                   reason="the terminal refunded money the till does not know about")


def _numbering(s: Session, tenant_id: str) -> _Finding:
    """R5: tenant receipt and refund numbers are 1..n without gaps or
    repeats; per-register series (K1-000123) have no repeats. A gap in a
    register series is a warning: it is legitimate after an owner moved the
    series floor, and the journal verification explains it."""
    f = _Finding("R5.numbering", "Tšekinumbrid järjest, kordusteta")
    for name, col in (("receipt", Sale.receipt_no), ("refund", Refund.refund_no)):
        model = Sale if name == "receipt" else Refund
        nos = sorted(n for (n,) in s.execute(select(col).where(model.tenant_id == tenant_id)))
        f.checked += len(nos)
        if nos != list(range(1, len(nos) + 1)):
            f.fail(series=name, numbers_seen=len(nos), max=nos[-1] if nos else 0,
                   missing=sorted(set(range(1, (nos[-1] if nos else 0) + 1)) - set(nos))[:MAX_EXAMPLES],
                   repeated=[n for n, c in Counter(nos).items() if c > 1][:MAX_EXAMPLES])
    by_reg = defaultdict(list)
    for reg, n in s.execute(select(Sale.register_id, Sale.register_receipt_no).where(
            Sale.tenant_id == tenant_id, Sale.register_receipt_no.is_not(None))):
        by_reg[reg].append(int(n))
    for reg, nos in by_reg.items():
        nos.sort()
        if len(set(nos)) != len(nos):
            f.fail(series="register", register_id=reg, repeated=[n for n, c in Counter(nos).items() if c > 1])
        elif nos[-1] - nos[0] + 1 != len(nos):
            f.wait(series="register", register_id=reg, first=nos[0], last=nos[-1], count=len(nos),
                   note="gap in the register series: a till's sale that waits for review or was dismissed, "
                        "or a change of the series floor")
    for key, col, why in (
            ("receipt_label", Sale.receipt_label, "a till lost its database before it sent the first one"),
            ("refund_label", Refund.refund_label, "one sale was refunded in two places before they met")):
        for label, n in s.execute(select(col, func.count()).where(col.class_.tenant_id == tenant_id, col.is_not(None))
                                  .group_by(col).having(func.count() > 1).order_by(col)):
            f.wait(series="label", **{key: label}, count=int(n), note=f"two customers hold the same number: {why}")
    return f


# -------------------------------------------------------------------- events


def _events_by_aggregate(s: Session, tenant_id: str, type_: str) -> dict[str, list[OutboxEvent]]:
    out = defaultdict(list)
    for ev in s.scalars(select(OutboxEvent).where(OutboxEvent.tenant_id == tenant_id, OutboxEvent.type == type_)):
        out[ev.aggregate_id].append(ev)
    return out


def _events_per_document(s: Session, tenant_id: str) -> _Finding:
    """R6: every sale has exactly one ``pos.sale.completed`` and every refund
    exactly one ``pos.refund.completed`` with an intact payload hash and the
    same totals; no event points to a document that does not exist."""
    f = _Finding("R6.events_per_document", "Iga müük/tagastus = täpselt üks terve sündmus")
    for type_, model, total_of in (("pos.sale.completed", Sale, lambda d: d.total_cents),
                                   ("pos.refund.completed", Refund, lambda d: d.total_cents)):
        evs = _events_by_aggregate(s, tenant_id, type_)
        docs = {d.id: d for d in s.scalars(select(model).where(model.tenant_id == tenant_id))}
        for doc_id, doc in docs.items():
            f.checked += 1
            got = evs.get(doc_id, [])
            if len(got) != 1:
                f.fail(document=doc_id, event_type=type_, events=len(got))
                continue
            ev = got[0]
            if hashlib.sha256(ev.payload.encode()).hexdigest() != ev.payload_hash:
                f.fail(document=doc_id, event_id=ev.id, reason="payload hash mismatch")
            elif json.loads(ev.payload).get("total_cents") != total_of(doc):
                f.fail(document=doc_id, event_id=ev.id, reason="event total differs from the document")
        for doc_id in set(evs) - set(docs):
            f.fail(event_type=type_, aggregate_id=doc_id, reason="event without its document")
    return f


def _event_pipeline(s: Session, tenant_id: str) -> _Finding:
    """R7: every consumer is caught up, nothing is dead-lettered or blocked.
    Lag alone is a warning (the worker may simply not have run yet)."""
    f = _Finding("R7.event_pipeline", "Sündmuste töötlejad on järel, surnud kirju pole")
    from .events import CONSUMERS

    head = events.latest_seq(s, tenant_id)
    cursors = {c.name: c for c in s.scalars(select(EventConsumer).where(EventConsumer.tenant_id == tenant_id))}
    for name in sorted(CONSUMERS):
        f.checked += 1
        c = cursors.get(name)
        cursor = c.cursor if c else 0
        if c is not None and c.blocked_at is not None:
            f.fail(consumer=name, reason="blocked", failing_seq=c.failing_seq, error=c.last_error)
        elif c is not None and c.failing_seq is not None:
            # Retrying with backoff: not "just lag". Show WHY, so a manager can fix the
            # cause (e.g. an outlet without a default warehouse) before it blocks.
            f.wait(consumer=name, reason="retrying", failing_seq=c.failing_seq, attempts=c.attempts,
                   error=c.last_error, cursor=cursor, head=head, lag=head - cursor)
        elif cursor < head:
            f.wait(consumer=name, cursor=cursor, head=head, lag=head - cursor)
    for dl in s.scalars(select(DeadLetter).where(DeadLetter.tenant_id == tenant_id, DeadLetter.resolved_at.is_(None))):
        f.fail(consumer=dl.consumer, event_id=dl.event_id, recorded_seq=dl.recorded_seq, reason="dead letter",
               error=dl.error)
    return f


def _applied(s: Session, tenant_id: str, consumer: str) -> set[str]:
    return set(s.scalars(select(InboxEntry.event_id).where(InboxEntry.tenant_id == tenant_id,
                                                           InboxEntry.consumer == consumer)))


def _books_export(s: Session, tenant_id: str) -> _Finding:
    """R8: each sale/refund event applied by ``books.export`` has exactly one
    export row with its event hash. An acknowledgement also needs a matching
    durable receipt; a frozen plan may still be awaiting that receipt."""
    f = _Finding("R8.books_export", "Raamatupidamise ekspordijärjekord = müügi- ja tagastussündmused")
    applied = _applied(s, tenant_id, "books.export")
    rows = defaultdict(list)
    for r in s.scalars(select(ExportQueue).where(ExportQueue.tenant_id == tenant_id,
                                                 ExportQueue.destination == "books")):
        rows[r.event_id].append(r)
    proofs = {p.export_id: p for p in s.execute(select(
        BooksDelivery.export_id, BooksDelivery.source_hash, BooksDelivery.receipt_id, BooksDelivery.verified_at,
    ).where(BooksDelivery.tenant_id == tenant_id))}
    by_id = {row.id: row for batch in rows.values() for row in batch}
    for export_id, proof in proofs.items():
        row = by_id.get(export_id)
        if row is None or row.payload_hash != proof.source_hash:
            f.fail(export_id=export_id, reason="accounting plan without matching source export")
    relevant = {ev.id: ev for ev in s.scalars(select(OutboxEvent).where(
        OutboxEvent.tenant_id == tenant_id, OutboxEvent.type.in_({t for t, _ in BOOKS_EVENTS})))
        if (ev.type, ev.version) in BOOKS_EVENTS}
    for ev_id, ev in relevant.items():
        f.checked += 1
        if ev_id not in applied:
            f.wait(event_id=ev_id, event_type=ev.type, reason="not exported yet")
        elif len(rows.get(ev_id, [])) != 1 or rows[ev_id][0].payload_hash != ev.payload_hash:
            f.fail(event_id=ev_id, event_type=ev.type, export_rows=len(rows.get(ev_id, [])))
        else:
            row = rows[ev_id][0]
            proof = proofs.get(row.id)
            if row.status == "acknowledged":
                if not (row.receipt_id or "").strip():
                    f.fail(event_id=ev_id, event_type=ev.type, reason="acknowledged without receipt id")
                elif proof is None or proof.receipt_id != row.receipt_id or proof.verified_at is None:
                    f.fail(event_id=ev_id, event_type=ev.type, reason="acknowledged without matching stored proof")
            elif row.receipt_id is not None or (proof is not None and proof.receipt_id is not None):
                f.fail(event_id=ev_id, event_type=ev.type, reason="receipt on an unacknowledged export")
    for ev_id in set(rows) - set(relevant):
        f.fail(event_id=ev_id, reason="export row without a books event")
    pending = sum(r.status != "acknowledged" for batch in rows.values() for r in batch)
    if pending:
        # No delivery adapter exists yet (AXAR CONNECT is not in main): rows wait here.
        f.wait(export_rows_not_acknowledged=pending, reason="no accounting delivery adapter in main yet")
    return f


def _stock_consumption(s: Session, tenant_id: str) -> _Finding:
    """R9: every sale applied by ``stock.consume`` consumed stock for each of
    its stocked lines (recipe ingredients or the stocked item), and no sale
    consumption points to a sale that does not exist."""
    f = _Finding("R9.stock_consumption", "Iga müügi laoliikumised on olemas (retsept / laokaup)")
    applied = dict(s.execute(select(InboxEntry.event_id, InboxEntry.processed_at).where(
        InboxEntry.tenant_id == tenant_id, InboxEntry.consumer == "stock.consume")).all())
    events_by_sale = {ev.aggregate_id: ev for ev in s.scalars(select(OutboxEvent).where(
        OutboxEvent.tenant_id == tenant_id, OutboxEvent.type == "pos.sale.completed"))}
    moved = defaultdict(set)   # sale_id -> {line_no}
    exact = defaultdict(set)   # sale_id -> {(ref_line, item_id, warehouse_id, qty taken out)}
    for ref_id, ref_line, item_id, wh, qty in s.execute(select(
            StockMovement.ref_id, StockMovement.ref_line, StockMovement.item_id,
            StockMovement.warehouse_id, StockMovement.qty_micro).where(
            StockMovement.tenant_id == tenant_id, StockMovement.kind == "sale_consumption")):
        try:
            number, _ = decode_component(ref_line)
            moved[ref_id].add(number)
        except StockReferenceError:
            f.fail(sale_id=ref_id, reason="invalid stock component reference")
        exact[ref_id].add((int(ref_line), int(item_id), int(wh), -int(qty)))
    planned = dict(s.execute(select(Sale.id, Sale.stock_warehouse_id).where(
        Sale.tenant_id == tenant_id, Sale.consumption_planned.is_(True))).all())
    plans = defaultdict(set)
    plan_rows = defaultdict(list)
    for p in s.scalars(select(SaleConsumptionPlan).where(SaleConsumptionPlan.tenant_id == tenant_id)):
        plans[p.sale_id].add((p.ref_line, p.item_id, p.warehouse_id, p.qty_micro))
        plan_rows[p.sale_id].append(p)
    source = {p.sku: services.stock_source(s, tenant_id, p)     # variants follow their base
              for p in s.scalars(select(Product).where(Product.tenant_id == tenant_id))}

    def due(sku: str, at: datetime) -> bool:
        """Was this offer stocked when the sale was applied? Unknown since when = judged as it is now."""
        p = source.get(sku)
        return p is not None and p.stock_mode != "none" and (p.stock_since is None or at >= p.stock_since)

    products = {p.sku: p for p in s.scalars(select(Product).where(Product.tenant_id == tenant_id))}
    goods = _Kept(s, tenant_id, ProductStockSetting, "product_id",
                  lambda x: (x.mode, x.item_id if x.mode == "item" else None))
    places = _Kept(s, tenant_id, SalesWarehouseSetting, "location_id", lambda x: x.warehouse_id)
    moments = {x.id: x for x in s.execute(select(Sale.id, Sale.created_at, Register.location_id)
                                          .join(Register, Register.id == Sale.register_id)
                                          .where(Sale.tenant_id == tenant_id, Sale.consumption_planned.is_(True)))}
    sale_days = dict(s.execute(select(Sale.id, Sale.business_date).where(Sale.tenant_id == tenant_id)).all())
    given = {}  # proven direct original quantity for physical refunds
    for sale_id, ev in events_by_sale.items():
        f.checked += 1
        valid_plan = False
        if sale_id in planned:
            # Validate provenance even before applying; old component 100
            # could share the next sale line's identity.
            try:
                quantities = {n: ln["quantity"] for n, ln in enumerate(json.loads(ev.payload)["lines"], 1)}
                plan_modes(plan_rows.get(sale_id, []), quantities, planned[sale_id])
                valid_plan = True
            except (StockReferenceError, ValueError, TypeError, KeyError):
                f.fail(sale_id=sale_id, reason="ambiguous frozen stock component reference")
        if ev.id not in applied:
            f.wait(sale_id=sale_id, reason="stock not consumed yet")
            continue
        if sale_id in planned:
            # movements must be exactly the frozen plan, not today's settings.
            if exact.get(sale_id, set()) != plans.get(sale_id, set()):
                f.fail(sale_id=sale_id, reason="stock movements differ from the sale's consumption plan",
                       missing=sorted(plans.get(sale_id, set()) - exact.get(sale_id, set())),
                       unexpected=sorted(exact.get(sale_id, set()) - plans.get(sale_id, set())))
            elif valid_plan:
                if doubt := _source_doubt(ev, plan_rows.get(sale_id, []), moments[sale_id], applied[ev.id],
                                          products, goods, places):
                    f.wait(sale_id=sale_id, **doubt)
                for p in plan_rows.get(sale_id, []):
                    if p.recipe_id is None:
                        given[sale_id, decode_component(p.ref_line)[0]] = p.qty_micro
            continue
        lines = json.loads(ev.payload)["lines"]
        want = {n for n, ln in enumerate(lines, start=1) if due(ln["sku"], applied[ev.id])}
        missing = sorted(want - moved.get(sale_id, set()))
        if not missing:
            continue
        if moved.get(sale_id):
            # One transaction consumes the whole sale: a partial set is wrong, unless a line had nothing to
            # take yet (F104: sold offline before its first recipe, together with goods already stocked).
            early = [n for n in missing if inventory.source_on(
                s, tenant_id, source[lines[n - 1]["sku"]], sale_days[sale_id]) == (None, None)]
            if early:
                f.wait(sale_id=sale_id, missing_lines=early, reason="sold before the product had a recipe")
            if wrong := sorted(set(missing) - set(early)):
                f.fail(sale_id=sale_id, missing_lines=wrong)
        else:
            # nothing moved: either the products became stocked after this sale was
            # applied (legitimate; the stock settings are not versioned yet) or the
            # consumer skipped it. Not provable from the registers alone: shown for review.
            f.wait(sale_id=sale_id, missing_lines=missing,
                   reason="no stock movement although the products are stocked now")
    for sale_id in set(moved) - set(sale_days):
        f.fail(sale_id=sale_id, reason="stock movement for a sale that does not exist")
    _refund_restocks(s, tenant_id, f, applied, given)
    return f


class _Kept:
    """F107: the kept history of one stock setting, asked for one sale.

    A change within a minute of the sale counts either way (the sale may have been under way)."""

    NEAR = timedelta(minutes=1)

    def __init__(self, s: Session, tenant_id: str, model, owner: str, value) -> None:
        self.value, self.rows = value, defaultdict(list)
        for x in s.scalars(select(model).where(model.tenant_id == tenant_id).order_by(model.id)):
            self.rows[getattr(x, owner)].append(x)

    def silent(self, owner: int, planned: datetime) -> bool:
        """Never changed, or the sale's plan was made before the history began: nothing to compare."""
        return not self.rows.get(owner) or planned < self.rows[owner][0].since

    def proven(self, owner: int, at: datetime) -> bool:
        return self.rows[owner][0].since <= at

    def around(self, owner: int, at: datetime) -> set:
        kept = self.rows[owner]
        return {self.value(x) for x, nxt in zip(kept, [*kept[1:], None])
                if x.since <= at + self.NEAR and (nxt is None or nxt.since >= at - self.NEAR)}


def _source_doubt(ev: OutboxEvent, rows: list, sale, applied: datetime, products: dict, goods: _Kept,
                  places: _Kept) -> dict | None:
    """What a planned sale took against what was set up when it was made: the arithmetic of a wrong item balances too."""
    at, planned = sale.created_at, min((x.created_at for x in rows), default=applied)
    took = defaultdict(set)
    for x in rows:
        took[decode_component(x.ref_line)[0]].add(("item", x.item_id) if x.recipe_id is None else ("recipe", None))
    wrong, unknown = [], []
    for n, ln in enumerate(json.loads(ev.payload)["lines"], start=1):
        p = products.get(ln["sku"])
        if p is None or goods.silent(p.id, planned):
            continue
        could, known = goods.around(p.id, at), goods.proven(p.id, at)
        if ("none", None) in could and p.variant_of_id is not None:
            if goods.silent(p.variant_of_id, planned):
                continue
            could |= goods.around(p.variant_of_id, at)
            known = known and goods.proven(p.variant_of_id, at)
        if not known:
            # An empty consumption plan is not evidence that the earlier offer was untracked.
            unknown.append(n)
        elif any(mode == "item" for mode, _ in could | took[n]) and not (took[n] and took[n] <= could):
            wrong += [] if not took[n] and ("none", None) in could else [n]
    if rows and not places.silent(sale.location_id, planned):
        if not places.proven(sale.location_id, at):
            unknown = unknown or sorted(took)
        elif not {x.warehouse_id for x in rows} <= places.around(sale.location_id, at):
            return {"lines": sorted(took), "reason": "took from another warehouse than was set when it was made"}
    if wrong:
        return {"lines": wrong, "reason": "took other goods than were linked when it was made"}
    if unknown:
        return {"lines": unknown, "reason": "made before the stock settings were kept; what was linked then is not proven"}
    return None


def _refund_restocks(s: Session, tenant_id: str, f: _Finding, applied: Container[str], given: dict) -> None:
    """R9 part 2 (#48): every refund line marked "restock" whose refund event
    was applied put the goods back exactly once, only lines marked restock
    did, and no sale line got back more than it gave out."""
    ref_events = {ev.aggregate_id: ev.id for ev in s.scalars(select(OutboxEvent).where(
        OutboxEvent.tenant_id == tenant_id, OutboxEvent.type == "pos.refund.completed"))}
    back = defaultdict(int)       # (refund_id, line_no) -> movements
    for ref_id, ref_line in s.execute(select(StockMovement.ref_id, StockMovement.ref_line).where(
            StockMovement.tenant_id == tenant_id, StockMovement.kind == "refund_restock")):
        back[(ref_id, int(ref_line))] += 1
    restocked = defaultdict(int)  # (sale_id, line_no) -> qty_micro back
    marked = set()
    rows = s.execute(select(RefundLine, SaleLine).join(SaleLine, SaleLine.id == RefundLine.sale_line_id)
                     .where(RefundLine.tenant_id == tenant_id, RefundLine.disposition == "restock"))
    for rl, sl in rows:
        f.checked += 1
        key = (rl.refund_id, rl.line_no)
        marked.add(key)
        if ref_events.get(rl.refund_id) not in applied:
            f.wait(refund_id=rl.refund_id, line_no=rl.line_no, reason="restock not applied yet")
            continue
        if not given.get((sl.sale_id, sl.line_no)):
            f.wait(refund_id=rl.refund_id, line_no=rl.line_no,
                   reason="restock asked, but the sale never took this item from stock")
            continue
        if back.get(key, 0) != 1:
            f.fail(refund_id=rl.refund_id, line_no=rl.line_no, movements=back.get(key, 0),
                   reason="restocked line must have exactly one stock movement")
        restocked[(sl.sale_id, sl.line_no)] += rl.quantity * QTY_SCALE
    for key in set(back) - marked:
        f.fail(refund_id=key[0], line_no=key[1], reason="stock put back for a line not marked restock")
    for key, q in restocked.items():
        if q > given.get(key, 0):
            f.fail(sale_id=key[0], line_no=key[1], restocked_micro=q, consumed_micro=given.get(key, 0),
                   reason="more put back than the sale took out")


def _transfer_batch_evidence(s: Session,tenant_id: str,f: _Finding) -> None:
    expected={}
    for batch,intent in s.execute(select(StockTransferBatch,StockTransferIntent).outerjoin(StockTransferIntent,
            (StockTransferIntent.tenant_id==StockTransferBatch.tenant_id)&(StockTransferIntent.request_key==StockTransferBatch.request_key))
            .where(StockTransferBatch.tenant_id==tenant_id)):
        if intent is not None and (intent.request_hash,intent.preview_hash,intent.created_by)!=(batch.request_hash,batch.preview_hash,batch.created_by):
            f.fail(reason="transfer batch disagrees with prepared intent",batch_id=batch.id)
        try:
            data=json.loads(batch.evidence_json)
            if data["batch_id"]!=batch.id or not data["posted"] or not data["legs"]:
                raise ValueError("invalid batch")
            for n,leg in enumerate(data["legs"],1):
                ref=leg["transfer_id"]
                i=leg["item"]["id"];w=leg["source"]["id"];d=leg["destination"]["id"];q=leg["quantity"]["qty_micro"];v=leg["value_cents"]
                if ref!=f"{batch.id}:{n}" or ref in expected or not isinstance(q,int) or q<=0 or w==d:
                    raise ValueError("invalid transfer leg")
                expected[ref]=[("transfer_out",i,w,-q,-v,0,1),("transfer_in",i,d,q,v,0,1)]
        except (ValueError,TypeError,KeyError):
            f.fail(reason="invalid transfer batch evidence",batch_id=batch.id)
    refs=list(expected)
    for start in range(0,len(refs),500):
        chunk=refs[start:start+500];actual=defaultdict(list)
        for m in s.scalars(select(StockMovement).where(StockMovement.tenant_id==tenant_id,
                     StockMovement.ref_type=="transfer",StockMovement.ref_id.in_(chunk))):
            actual[m.ref_id].append((m.kind,m.item_id,m.warehouse_id,m.qty_micro,m.value_cents,m.cogs_cents,m.ref_line))
        for ref in chunk:
            f.checked+=1
            if sorted(actual[ref])!=sorted(expected[ref]):
                f.fail(reason="transfer batch leg disagrees with ledger",transfer_id=ref)


def _stock_ledger(s: Session, tenant_id: str) -> _Finding:
    """R10: every stock balance equals the sum of its movements (qty and
    value). Negative stock is allowed by design but listed as a warning."""
    f = _Finding("R10.stock_ledger", "Laoseis = laoliikumiste summa")
    r = inventory.reconcile(s, tenant_id)
    f.checked = s.scalar(select(func.count()).select_from(StockMovement)
                         .where(StockMovement.tenant_id == tenant_id)) or 0
    for m in r["mismatches"]:
        f.fail(**m)
    for n in r["negative_stock"]:
        f.wait(reason="negative stock", **n)
    f.checked += r["purchase_cost_evidence"]["checked"]
    for row in r["purchase_cost_evidence"]["open"]:
        f.wait(**row)
    _transfer_batch_evidence(s,tenant_id,f)
    return f


# ------------------------------------------------------------ orders & money due


def _orders_and_kitchen(s: Session, tenant_id: str) -> _Finding:
    """R11: a settled order points to a sale with the same lines; what went to
    the kitchen equals the order's sent quantities."""
    f = _Finding("R11.orders_kitchen", "Tellimus = müük; köögi tšekid = saadetud kogused")
    from .models import OrderVoid

    # A merged bill's tickets count under the bill that now holds its lines (owner 07.12).
    merged = dict(s.execute(select(Order.id, Order.merged_into).where(
        Order.tenant_id == tenant_id, Order.merged_into.is_not(None))).all())

    def holder(oid):
        seen = set()
        while oid in merged and oid not in seen:
            seen.add(oid)
            oid = merged[oid]
        return oid

    ticket_qty = defaultdict(int)
    void_qty: dict[str, tuple] = {}
    for tid, kind, order_id, pid, q in s.execute(
            select(KitchenTicket.id, KitchenTicket.kind, KitchenTicket.order_id,
                   KitchenTicketLine.product_id, KitchenTicketLine.quantity)
            .join(KitchenTicketLine, KitchenTicketLine.ticket_id == KitchenTicket.id)
            .where(KitchenTicket.tenant_id == tenant_id)):
        # a void ticket takes back what an earlier ticket sent (owner 07.12 "tühistus")
        ticket_qty[(holder(order_id), int(pid))] += -int(q) if kind == "void" else int(q)
        if kind == "void":
            void_qty[tid] = (order_id, int(pid), int(q))
    # Items moved to another bill (owner 08.12) take their sent units with them; their
    # tickets stay where they were printed.
    from .models import OrderLineMove
    for frm, to, pid, sent in s.execute(select(OrderLineMove.from_order_id, OrderLineMove.to_order_id,
                                               OrderLineMove.product_id, OrderLineMove.sent_quantity)
                                        .where(OrderLineMove.tenant_id == tenant_id)):
        ticket_qty[(holder(frm), int(pid))] -= int(sent)
        ticket_qty[(holder(to), int(pid))] += int(sent)
    # F66: a bill passes on only units it holds, else the kitchen screen names a wrong table.
    from .models import KitchenLineDelivery, KitchenLineMove
    units: dict[tuple, int] = defaultdict(int)
    for lid, order_id, q in s.execute(select(KitchenTicketLine.id, KitchenTicket.order_id, KitchenTicketLine.quantity)
                                      .join(KitchenTicket, KitchenTicket.id == KitchenTicketLine.ticket_id)
                                      .where(KitchenTicket.tenant_id == tenant_id, KitchenTicketLine.id.in_(
                                          select(KitchenLineMove.ticket_line_id).where(KitchenLineMove.tenant_id == tenant_id)
                                          .union(select(KitchenLineDelivery.ticket_line_id).where(
                                              KitchenLineDelivery.tenant_id == tenant_id))))):
        units[(lid, order_id)] += int(q)
    for m in s.scalars(select(KitchenLineMove).where(KitchenLineMove.tenant_id == tenant_id).order_by(KitchenLineMove.id)):
        f.checked += 1
        units[(m.ticket_line_id, m.from_order_id)] -= m.quantity
        units[(m.ticket_line_id, m.to_order_id)] += m.quantity
        if units[(m.ticket_line_id, m.from_order_id)] < 0:
            f.fail(kitchen_line_move_id=m.id, reason="more units left a bill than the kitchen made for it")
    for d in s.scalars(select(KitchenLineDelivery).where(KitchenLineDelivery.tenant_id == tenant_id)):
        f.checked += 1
        units[(d.ticket_line_id, d.order_id)] -= d.quantity
        if units[(d.ticket_line_id, d.order_id)] < 0:
            f.fail(kitchen_line_delivery_id=d.id, reason="more units taken to a table than the kitchen made for it")
    for v in s.scalars(select(OrderVoid).where(OrderVoid.tenant_id == tenant_id)):
        f.checked += 1
        if void_qty.pop(v.ticket_id, None) != (v.order_id, v.product_id, v.quantity):
            f.fail(void_id=v.id, ticket_id=v.ticket_id, reason="void record and void ticket differ")
    for tid in void_qty:
        f.fail(ticket_id=tid, reason="void ticket without a void record (reason, approver)")
    on_lines: set[tuple] = set()
    covered = defaultdict(int)
    for oid, amount in s.execute(select(Payment.order_id, Payment.amount_cents).where(
            Payment.tenant_id == tenant_id, Payment.status.in_(SETTLING))):
        covered[oid] += int(amount)
    for o in s.scalars(select(Order).where(Order.tenant_id == tenant_id)):
        f.checked += 1
        if o.status == "merged" and (o.lines or o.merged_into is None):
            f.fail(order_id=o.id, merged_into=o.merged_into, lines=len(o.lines),
                   reason="a merged bill keeps no lines and names the bill that holds them")
        # A product may be on several lines (0054). Tickets, voids and moves name the product, so
        # the kitchen's units are compared with all its lines together.
        per_product: dict[int, list[int]] = defaultdict(lambda: [0, 0])
        for ln in o.lines:
            per_product[ln.product_id][0] += ln.quantity
            per_product[ln.product_id][1] += ln.sent_quantity
            if not 0 <= ln.sent_quantity <= ln.quantity:
                f.fail(order_id=o.id, line_id=ln.id, product_id=ln.product_id, ordered=ln.quantity,
                       sent=ln.sent_quantity, reason="more of a line was sent than is on it")
        for pid, (ordered, sent) in per_product.items():
            on_lines.add((o.id, pid))
            if ticket_qty.get((o.id, pid), 0) != sent:
                f.fail(order_id=o.id, product_id=pid, ordered=ordered, sent=sent,
                       on_tickets=ticket_qty.get((o.id, pid), 0))
        if o.status in ("paid", "invoiced", "closed") and o.sale_id is None:
            f.fail(order_id=o.id, status=o.status, reason="settled order without a sale")
        bill_total = s.get(Sale, o.sale_id).total_cents if o.sale_id else _order_total(s, tenant_id, o)
        if covered.get(o.id, 0) > bill_total:
            f.fail(order_id=o.id, covered_cents=covered[o.id], total_cents=bill_total,
                   reason="payments exceed the bill (e.g. a late card approval): refund the difference")
        if o.sale_id is None and o.id in covered and covered[o.id] >= bill_total:
            f.fail(order_id=o.id, status=o.status, covered_cents=covered[o.id],
                   reason="bill fully covered by payments but no receipt issued")
        if o.sale_id is not None:
            sale = s.get(Sale, o.sale_id)
            want = sorted((ln.product_id, ln.quantity) for ln in services.with_extras(
                [services.line_request(ln) for ln in o.lines if ln.quantity > 0]))
            got = sorted((ln.product_id, ln.quantity) for ln in sale.lines) if sale else None
            if got != want:
                f.fail(order_id=o.id, sale_id=o.sale_id, order_lines=want, sale_lines=got)
    for (oid, pid), net in ticket_qty.items():
        if oid is not None and (oid, pid) not in on_lines and net != 0:  # fully voided line: tickets net to 0
            f.fail(order_id=oid, product_id=pid, ordered=0, sent=0, on_tickets=net)
    return f


def _sale_prices(s: Session, tenant_id: str) -> _Finding:
    """R14 (P1-1a): every sale line's unit price is the approved price that was
    valid for that outlet at the moment of the sale (or, for a till's own sale,
    the earlier approved price the till still had: proved again here from its
    entry); every approved price was
    approved by someone other than its proposer (four eyes)."""
    from . import catalog, combos
    from .models import ComboVersion, PriceVersion, TimePrice

    f = _Finding("R14.sale_prices", "Müügihind = sel hetkel kehtinud kinnitatud hind; neli silma")
    products = {p.id: p for p in s.scalars(select(Product).where(Product.tenant_id == tenant_id))}
    cache: dict[tuple, int | None] = {}
    for sale in s.scalars(select(Sale).where(Sale.tenant_id == tenant_id).order_by(Sale.created_at)):
        loc = sale.register.location_id
        for ln in sale.lines:
            f.checked += 1
            p = products.get(ln.product_id)
            if p is not None and p.kind == "open_price":
                # "vaba summa": the typed amount; the server checked it against the POS limit
                if ln.unit_price_cents < 1:
                    f.fail(sale_id=sale.id, line_no=ln.line_no, product_id=ln.product_id,
                           charged_cents=ln.unit_price_cents, reason="open price must be positive")
                continue
            key = (ln.product_id, loc, sale.created_at)
            if key not in cache:
                p = products.get(ln.product_id)
                cache[key] = catalog.resolve(s, tenant_id, p, loc, sale.created_at)[0] if p else None
            if (cache[key] != ln.unit_price_cents and not _held_unit(s, sale, ln, p)
                    and ln.unit_price_cents != _older_unit(s, sale, ln)):
                f.fail(sale_id=sale.id, line_no=ln.line_no, product_id=ln.product_id, location_id=loc,
                       charged_cents=ln.unit_price_cents, valid_price_cents=cache[key],
                       at=sale.created_at.isoformat())
        if any(ln.combo_version_id for ln in sale.lines) and not combos.proved(s, tenant_id, sale.lines):
            f.fail(sale_id=sale.id, reason="a combo's lines do not add up to its approved price")
    for v in s.scalars(select(ComboVersion).where(ComboVersion.tenant_id == tenant_id, ComboVersion.status == "approved")):
        f.checked += 1
        if not v.decided_by or v.decided_by == v.created_by:
            f.fail(combo_version_id=v.id, reason="four eyes broken", proposed_by=v.created_by, approved_by=v.decided_by)
    for v in s.scalars(select(TimePrice).where(TimePrice.tenant_id == tenant_id, TimePrice.status == "approved")):
        f.checked += 1
        if not v.decided_by or v.decided_by == v.created_by:
            f.fail(time_price_id=v.id, product_id=v.product_id, reason="four eyes broken", proposed_by=v.created_by, approved_by=v.decided_by)
    for v in s.scalars(select(PriceVersion).where(PriceVersion.tenant_id == tenant_id,
                                                  PriceVersion.status == "approved")):
        f.checked += 1
        if v.created_by == "system:legacy":
            continue
        if not v.decided_by or v.decided_by == v.created_by:
            f.fail(price_version_id=v.id, product_id=v.product_id, reason="four eyes broken",
                   proposed_by=v.created_by, approved_by=v.decided_by)
    return f


def _held_unit(s: Session, sale: Sale, ln, product) -> bool:
    """F62: the price the goods were put on the bill at, proved from the approved prices of that moment."""
    from . import catalog, extras, offline

    if product is None:
        return False
    if ln.extra_of:
        held_since = {x.priced_at for raw in s.scalars(select(OrderLine.extras).join(Order, Order.id == OrderLine.order_id).where(
            Order.tenant_id == sale.tenant_id, Order.sale_id == sale.id, OrderLine.extras.is_not(None)))
            for x in extras.load(raw) if (x.product_id, x.held_price_cents) == (ln.product_id, ln.unit_price_cents) and x.priced_at}
    else:
        held_since = s.scalars(select(OrderLine.priced_at).join(Order, Order.id == OrderLine.order_id).where(
        Order.tenant_id == sale.tenant_id, Order.sale_id == sale.id, OrderLine.product_id == ln.product_id,
        OrderLine.held_price_cents == ln.unit_price_cents, OrderLine.priced_at.is_not(None))
        .distinct().order_by(OrderLine.priced_at)).all()
    return any(catalog.was_price(s, sale.tenant_id, product, sale.register.location_id, ln.unit_price_cents, at,
                                 offline.offline_limit_hours(s, sale.tenant_id)) for at in held_since)


def _older_unit(s: Session, sale: Sale, ln) -> int | None:
    from . import sync

    row = s.scalar(select(DeviceInbox).where(DeviceInbox.tenant_id == sale.tenant_id, DeviceInbox.sale_id == sale.id,
                                             DeviceInbox.entry_type == "sale", DeviceInbox.status.in_(("accepted", "resolved"))))
    proof = sync.older_price(s, row) if row is not None else None
    rows = proof["lines"] if proof else []
    return rows[ln.line_no - 1]["charged_unit_cents"] if 0 < ln.line_no <= len(rows) else None


def _order_total(s: Session, tenant_id: str, o: Order) -> int:
    """Current price of an open bill (same pricing as the bill screen)."""
    from datetime import datetime, timezone

    from .payments import _lines

    if not o.lines:
        return 0
    now = datetime.now(timezone.utc)
    try:
        return sum(x.gross_cents for x in services._price_lines(s, tenant_id, _lines(o), now.date(), None,
                                                                location_id=o.location_id, at=now))
    except services.DomainError:  # e.g. a product no longer sold here: cannot be "fully covered"
        return 2 ** 62


def _receivables(s: Session, tenant_id: str) -> _Finding:
    """R12: a transfer receivable never collects more than it is for (laekunud + krediteeritud ≤ summa),
    its status follows the money, and what was credited equals the transfer refunds (credit notes, #48)
    of its sale."""
    from .payments import invoice_status

    f = _Finding("R12.receivables", "Arve laekumine + kreedit ≤ arve summa; staatus vastab; kreedit = tagastused")
    credited = dict(s.execute(select(Refund.original_sale_id, func.sum(Refund.total_cents))
                              .where(Refund.tenant_id == tenant_id, Refund.payment_method == "transfer")
                              .group_by(Refund.original_sale_id)).all())
    for inv in s.scalars(select(CustomerInvoice).where(CustomerInvoice.tenant_id == tenant_id)):
        f.checked += 1
        want = invoice_status(inv)
        if (inv.paid_cents < 0 or inv.credited_cents < 0 or inv.paid_cents + inv.credited_cents > inv.amount_cents
                or inv.status != want):
            f.fail(invoice_no=inv.invoice_no, amount_cents=inv.amount_cents, paid_cents=inv.paid_cents,
                   credited_cents=inv.credited_cents, status=inv.status, expected_status=want)
        refunded = int(credited.pop(inv.sale_id, 0) or 0) if inv.sale_id else 0
        if refunded != inv.credited_cents:
            f.fail(invoice_no=inv.invoice_no, credited_cents=inv.credited_cents, transfer_refunds_cents=refunded,
                   reason="credited amount differs from the transfer refunds of its sale")
    for sale_id, cents in credited.items():
        f.fail(sale_id=sale_id, transfer_refunds_cents=int(cents), reason="transfer refund without an invoice")
    # F106: money a person put on invoices from a bank line is never more than the line has left.
    lines = {t.id: t for t in s.scalars(select(BankTransaction).where(BankTransaction.tenant_id == tenant_id))}
    received: dict[str, int] = defaultdict(int)
    for t in lines.values():
        if t.invoice_id and t.allocated_cents:
            received[t.invoice_id] += t.allocated_cents
    placed: dict[int, int] = defaultdict(int)
    for d in s.scalars(select(BankLineDecision).where(BankLineDecision.tenant_id == tenant_id)):
        placed[d.bank_transaction_id] += d.amount_cents
        if d.invoice_id:
            received[d.invoice_id] += d.amount_cents
    for line_id, cents in placed.items():
        t = lines.get(line_id)
        if t is None or cents > max(t.amount_cents - t.allocated_cents, 0):
            f.fail(bank_line=line_id, decided_cents=cents, reason="more money decided than the bank line has")
    # ... and what an invoice has received is exactly the bank money that names it.
    for inv in s.scalars(select(CustomerInvoice).where(CustomerInvoice.tenant_id == tenant_id)):
        if inv.paid_cents != received.pop(inv.id, 0):
            f.fail(invoice_no=inv.invoice_no, paid_cents=inv.paid_cents, reason="paid differs from its bank money")
    for invoice_id in received:
        f.fail(invoice_id=invoice_id, reason="bank money on an unknown invoice")
    return f


def _sync_inbox(s: Session, tenant_id: str) -> _Finding:
    """R13 (central): every accepted till journal entry points to the
    document it created, and each document was created by one entry only.
    Quarantined entries wait for a manager; dismissal is not proof of money disposition."""
    f = _Finding("R13.offline_sync", "Kassade võrguühenduseta kirjed = keskserveri dokumendid")
    sales = set(s.scalars(select(Sale.id).where(Sale.tenant_id == tenant_id)))
    refunds = set(s.scalars(select(Refund.id).where(Refund.tenant_id == tenant_id)))
    drawers = {str(x) for x in s.scalars(select(DrawerSession.id).where(DrawerSession.tenant_id == tenant_id))}
    moves = set(s.scalars(select(DrawerCashMovement.id).where(DrawerCashMovement.tenant_id == tenant_id)))
    pools = {"refund": refunds, "drawer_open": drawers, "drawer_close": drawers, "cash_move": moves}
    seen = Counter()
    for row in s.scalars(select(DeviceInbox).where(DeviceInbox.tenant_id == tenant_id)):
        f.checked += 1
        if row.status in ("accepted", "resolved"):
            pool = pools.get(row.entry_type, sales)
            if row.sale_id is None or row.sale_id not in pool:
                f.fail(device_id=row.device_id, seq=row.seq, entry_id=row.entry_id, document=row.sale_id,
                       reason="accepted entry without its document")
            else:
                seen[row.entry_type, row.sale_id] += 1
        elif row.status == "quarantined" or sync.dismissed_money(row):
            f.wait(device_id=row.device_id, seq=row.seq, entry_id=row.entry_id,
                   status=row.status, entry_type=row.entry_type, **sync.money_claim(row),
                   reason=("dismissed money claim remains unverified" if sync.dismissed_money(row) else row.reason))
    for (_, doc), n in seen.items():
        if n > 1:
            f.fail(document=doc, entries=n, reason="one document created by several till entries")
    return f


# ---------------------------------------------------------------------- trace


def trace_sale(s: Session, tenant_id: str, sale_id: str) -> dict:
    """Every register one sale touched, in causal order."""
    sale = s.scalar(select(Sale).where(Sale.tenant_id == tenant_id, Sale.id == sale_id))
    if sale is None:
        raise services.NotFound("sale not found")
    refunds = list(s.scalars(select(Refund).where(Refund.tenant_id == tenant_id, Refund.original_sale_id == sale_id)
                             .order_by(Refund.refund_no)))
    order = s.scalar(select(Order).where(Order.tenant_id == tenant_id, Order.sale_id == sale_id))
    # a table bill's tickets hang on the order, a counter sale's ticket on the sale itself
    tickets = list(s.scalars(select(KitchenTicket).where(
        KitchenTicket.tenant_id == tenant_id,
        or_(KitchenTicket.sale_id == sale_id, KitchenTicket.order_id == order.id) if order
        else KitchenTicket.sale_id == sale_id)
        .order_by(KitchenTicket.ticket_no)))
    pays = list(s.scalars(select(Payment).where(Payment.tenant_id == tenant_id, Payment.order_id == order.id)
                          .order_by(Payment.created_at))) if order else []
    invoices = list(s.scalars(select(CustomerInvoice).where(CustomerInvoice.tenant_id == tenant_id,
                                                            CustomerInvoice.sale_id == sale_id)))
    doc_ids = [sale_id, *(r.id for r in refunds)] + ([order.id] if order else []) + [t.id for t in tickets]
    evs = list(s.scalars(select(OutboxEvent).where(OutboxEvent.tenant_id == tenant_id,
                                                   OutboxEvent.aggregate_id.in_(doc_ids))
                         .order_by(OutboxEvent.recorded_seq)))
    applied = defaultdict(list)
    for e_id, consumer, at in s.execute(select(InboxEntry.event_id, InboxEntry.consumer, InboxEntry.processed_at)
                                        .where(InboxEntry.tenant_id == tenant_id,
                                               InboxEntry.event_id.in_([e.id for e in evs]))):
        applied[e_id].append({"consumer": consumer, "at": at.isoformat()})
    moves = s.execute(
        select(StockMovement, Item.name, Item.uom, Warehouse.name)
        .outerjoin(Item, and_(Item.id == StockMovement.item_id, Item.tenant_id == tenant_id))
        .outerjoin(Warehouse, and_(Warehouse.id == StockMovement.warehouse_id, Warehouse.tenant_id == tenant_id))
        .where(StockMovement.tenant_id == tenant_id, or_(
            and_(StockMovement.ref_type == "sale", StockMovement.ref_id == sale_id),
            and_(StockMovement.ref_type == "refund", StockMovement.ref_id.in_([r.id for r in refunds])),
        ))
        .order_by(StockMovement.id)
    ).all()
    shares = s.execute(
        select(LateCostShare, SupplierDocument.doc_no, Supplier.name, Item.name)
        .join(SupplierDocument, and_(SupplierDocument.id == LateCostShare.document_id,
                                     SupplierDocument.tenant_id == tenant_id))
        .outerjoin(Supplier, and_(Supplier.id == SupplierDocument.supplier_id, Supplier.tenant_id == tenant_id))
        .outerjoin(Item, and_(Item.id == LateCostShare.item_id, Item.tenant_id == tenant_id))
        .where(LateCostShare.tenant_id == tenant_id, LateCostShare.sale_id == sale_id)
        .order_by(LateCostShare.id)
    ).all()
    # Refund movements already include refund_late_cost. Refund shares explain
    # their source and must not be added to the total a second time.
    invoice_delta = sum(row.amount_cents for row, *_ in shares if not row.refund_id)
    posted_cogs = sum(m.cogs_cents for m, *_ in moves)
    exports = list(s.scalars(select(ExportQueue).where(ExportQueue.tenant_id == tenant_id,
                                                       ExportQueue.event_id.in_([e.id for e in evs]))))
    journal = list(s.scalars(select(DeviceJournalEntry).where(DeviceJournalEntry.tenant_id == tenant_id,
                                                              DeviceJournalEntry.entity_id.in_(doc_ids))))
    inbox = list(s.scalars(select(DeviceInbox).where(DeviceInbox.tenant_id == tenant_id,
                                                     DeviceInbox.sale_id.in_([sale_id, *(r.id for r in refunds)]))))
    # Do not let a recorded revenue export or an empty movement list imply
    # proven stock cost. Read-only, with the same tenant scope as this trace.
    from .books_mapping import MappingError
    from .books_stock import prove_stock_in_session
    stock_cost_evidence = []
    for doc, typ in [(sale, "pos.sale.completed"), *((r, "pos.refund.completed") for r in refunds)]:
        candidates = [e for e in evs if e.aggregate_id == doc.id and e.type == typ]
        evidence = {"document_id": doc.id, "type": typ, "status": "held", "cogs_cents": None}
        if len(candidates) == 1:
            ev = candidates[0]
            # Two workers: the proof needs both the movements and the accounting export row.
            if not {"stock.consume", "books.export"} <= {a["consumer"] for a in applied.get(ev.id, [])}:
                evidence["status"] = "pending"
            else:
                try:
                    proof = prove_stock_in_session(s, tenant_id, ev.id)
                    evidence.update(status="verified_movements", cogs_cents=proof.cogs_cents)
                except MappingError:
                    pass  # do not invent a zero; the existing rows remain visible for investigation
        stock_cost_evidence.append(evidence)
    # Add original line + component provenance only when frozen plan agrees.
    # An ambiguous legacy reference remains visible as raw ref_line but not a guessed owner.
    source_refs = {}
    if sale.consumption_planned:
        source_plan = list(s.scalars(select(SaleConsumptionPlan).where(
            SaleConsumptionPlan.tenant_id == tenant_id, SaleConsumptionPlan.sale_id == sale_id)))
        try:
            plan_modes(source_plan, {ln.line_no: ln.quantity for ln in sale.lines}, sale.stock_warehouse_id)
            source_refs = {p.ref_line: p for p in source_plan}
        except StockReferenceError:
            pass

    def source_fields(m):
        p = source_refs.get(m.ref_line) if m.ref_type == "sale" else None
        if p is None or (p.item_id, p.warehouse_id, p.qty_micro) != (m.item_id, m.warehouse_id, -m.qty_micro):
            return {"sale_line_no": None, "recipe_component_no": None}
        line, component = decode_component(m.ref_line)
        return {"sale_line_no": line, "recipe_component_no": component}

    reg = s.get(Register, sale.register_id)
    return {
        "sale": {"id": sale.id, "receipt_no": sale.receipt_no, "receipt_label": sale.receipt_label,
                 "register": reg.code if reg else None, "drawer_session_id": sale.drawer_session_id,
                 "business_date": sale.business_date.isoformat(), "payment_method": sale.payment_method,
                 "total_cents": sale.total_cents, "idempotency_key": sale.idempotency_key,
                 "correlation_id": sale.correlation_id,
                 "lines": [{"line_no": ln.line_no, "sku": ln.sku, "quantity": ln.quantity,
                            "gross_cents": ln.gross_cents} for ln in sale.lines]},
        "order": ({"id": order.id, "status": order.status, "table_id": order.table_id,
                   "lines": [{"product_id": ln.product_id, "quantity": ln.quantity, "sent": ln.sent_quantity}
                             for ln in order.lines]} if order else None),
        "kitchen_tickets": [{"id": t.id, "ticket_no": t.ticket_no, "status": t.status,
                             "lines": [{"product_id": ln.product_id, "quantity": ln.quantity} for ln in t.lines]}
                            for t in tickets],
        "payments": [{"id": p.id, "method": p.method, "status": p.status, "amount_cents": p.amount_cents,
                      "rounding_cents": p.rounding_cents, "provider_ref": p.provider_ref,
                      "idempotency_key": p.idempotency_key} for p in pays],
        "receivables": [{"invoice_no": i.invoice_no, "reference_no": i.reference_no, "amount_cents": i.amount_cents,
                         "paid_cents": i.paid_cents, "status": i.status} for i in invoices],
        "refunds": [{"id": r.id, "refund_no": r.refund_no, "refund_label": r.refund_label,
                     "total_cents": r.total_cents,
                     "cash_paid_cents": r.cash_paid_cents, "approved_by": r.approved_by,
                     "idempotency_key": r.idempotency_key,
                     "lines": [{"sale_line_id": ln.sale_line_id, "quantity": ln.quantity} for ln in r.lines]}
                    for r in refunds],
        "events": [{"seq": e.recorded_seq, "type": e.type, "version": e.version, "aggregate": e.aggregate_type,
                    "aggregate_id": e.aggregate_id, "correlation_id": e.correlation_id,
                    "applied_by": sorted(applied.get(e.id, []), key=lambda x: x["consumer"])} for e in evs],
        "stock_movements": [{"kind": m.kind, "item_id": m.item_id, "warehouse_id": m.warehouse_id,
                             "qty_micro": m.qty_micro, "value_cents": m.value_cents, "cogs_cents": m.cogs_cents,
                             "ref_id": m.ref_id, "ref_line": m.ref_line,
                             **source_fields(m),
                             "item_name": name, "uom": uom, "warehouse_name": warehouse,
                             "business_date": m.business_date.isoformat()}
                            for m, name, uom, warehouse in moves],
        "stock_cost_evidence": stock_cost_evidence,
        "late_cost": {
            "original_cogs_cents": sum(m.cogs_cents for m, *_ in moves if m.kind == "sale_consumption"),
            "refund_cogs_cents": sum(m.cogs_cents for m, *_ in moves if m.ref_type == "refund"),
            "invoice_delta_cents": invoice_delta,
            "current_cogs_cents": posted_cogs + invoice_delta,
            "shares": [{"document_id": row.document_id, "document_no": no, "supplier_name": supplier,
                        "sale_ref_line": row.sale_ref_line, "item_id": row.item_id, "item_name": item,
                        "warehouse_id": row.warehouse_id, "refund_id": row.refund_id or None,
                        "amount_cents": row.amount_cents, "posted_at": row.created_at.isoformat()}
                       for row, no, supplier, item in shares],
        },
        "accounting_export": [{"event_id": x.event_id, "event_type": x.event_type, "status": x.status,
                               "receipt_id": x.receipt_id} for x in exports],
        "device_journal": [{"stream": j.stream_id, "seq": j.seq, "entry_id": j.id, "type": j.entry_type}
                           for j in journal],
        "sync_inbox": [{"device_id": i.device_id, "seq": i.seq, "entry_id": i.entry_id, "status": i.status}
                       for i in inbox],
    }


def _day_closures(s: Session, tenant_id: str) -> _Finding:
    """R15: every Z report is intact and still matches the documents it froze."""
    from . import closing
    from .models import DayClosure

    f = _Finding("R15.day_closures", "Päeva sulgemise (Z) aruanne = tollased müügid, tagastused ja vahetused")
    for c in s.scalars(select(DayClosure).where(DayClosure.tenant_id == tenant_id).order_by(DayClosure.id)):
        f.checked += 1
        stored, now = closing.recompute(s, tenant_id, c)
        if stored != c.report_hash:
            f.fail(z_no=c.z_no, location_id=c.location_id, business_date=c.business_date.isoformat(),
                   what="report text changed", report_hash=c.report_hash, text_hash=stored)
        elif now != c.report_hash:
            f.fail(z_no=c.z_no, location_id=c.location_id, business_date=c.business_date.isoformat(),
                   what="documents changed after closing", report_hash=c.report_hash, recomputed_hash=now)
    return f


# Every invariant, in report order. Tests and screens count rules from here.
RULES = (
    _drawers,
    _sale_totals,
    _tenders,
    _refunds,
    _numbering,
    _events_per_document,
    _event_pipeline,
    _books_export,
    _stock_consumption,
    _stock_ledger,
    _orders_and_kitchen,
    _receivables,
    _sync_inbox,
    _sale_prices,
    _day_closures,
)
