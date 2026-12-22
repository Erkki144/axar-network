"""Read-only proof of the inventory half of a POS posting.

No delivery/ACK; the existing revenue export can already be frozen or posted.
A subsequent posting design must reserve a distinct immutable reference and
handle supplier invoice adjustments separately, not edit that revenue plan.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select

from . import books_delivery as delivery
from .stock_refs import component_ref, plan_modes, StockReferenceError
from .books_mapping import MappingError, _line_proof, _sale_plan
from .books_readback import JournalLine
from .db import bind_tenant
from .inventory import muldiv
from .models import (
    InboxEntry, LateCostShare, OutboxEvent, Refund, RefundLine, Sale, SaleConsumptionPlan,
    SaleLine, StockMovement, Warehouse, QTY_SCALE,
)


@dataclass(frozen=True)
class Movement:
    id: int
    kind: str
    item_id: int
    warehouse_id: int
    qty_micro: int
    value_cents: int
    cogs_cents: int
    ref_line: int


@dataclass(frozen=True)
class StockProof:
    event_id: str
    business_date: date
    location_id: int
    rows: tuple[Movement, ...]

    @property
    def cogs_cents(self) -> int:
        return sum(row.cogs_cents for row in self.rows)


@dataclass(frozen=True)
class StockAccounts:
    warehouse_id: int
    inventory: str
    cogs: str


def _applied(s, event):
    applied = s.scalar(select(InboxEntry).where(
        InboxEntry.tenant_id == event.tenant_id, InboxEntry.consumer == "stock.consume",
        InboxEntry.event_id == event.id))
    if applied is None or applied.recorded_seq != event.recorded_seq:
        raise MappingError("stock consumer has not committed this event")


def _movements(s, tenant, ref_type, ref_id):
    return list(s.scalars(select(StockMovement).where(
        StockMovement.tenant_id == tenant, StockMovement.ref_type == ref_type,
        StockMovement.ref_id == ref_id).order_by(StockMovement.id)))


def _payload(event):
    try:
        source = json.loads(event.payload)
    except (TypeError, ValueError) as exc:
        raise MappingError("invalid event payload") from exc
    if not isinstance(source, dict) or not isinstance(source.get("lines"), list):
        raise MappingError("invalid event payload")
    for line in source["lines"]:
        if not isinstance(line, dict) or any(isinstance(line.get(k), (list, dict)) for k in (
                "sku", "quantity", "gross_cents", "vat_rate_bp", "vat_cents", "unit_price_cents")):
            raise MappingError("invalid event line")
    return source


def _sale_rows(s, event):
    tenant = event.tenant_id
    source = _payload(event)
    if (event.type != "pos.sale.completed" or event.aggregate_type != "sale"
            or source.get("sale_id") != event.aggregate_id
            or hashlib.sha256(event.payload.encode()).hexdigest() != event.payload_hash):
        raise MappingError("invalid original sale event")
    _sale_plan(s, tenant, event, source)
    _applied(s, event)
    sale = s.scalar(select(Sale).where(Sale.tenant_id == tenant, Sale.id == event.aggregate_id))
    if not sale.consumption_planned:
        raise MappingError("legacy or unresolved sale consumption plan")
    plan = list(s.scalars(select(SaleConsumptionPlan).where(
        SaleConsumptionPlan.tenant_id == tenant, SaleConsumptionPlan.sale_id == sale.id)))
    rows = _movements(s, tenant, "sale", sale.id)
    try:
        plan_modes(plan, {ln.line_no: ln.quantity for ln in sale.lines}, sale.stock_warehouse_id)
    except StockReferenceError as exc:
        raise MappingError("ambiguous sale movement references") from exc
    if Counter((p.ref_line, p.item_id, p.warehouse_id, p.qty_micro) for p in plan) != Counter(
        (r.ref_line, r.item_id, r.warehouse_id, -r.qty_micro) for r in rows):
        raise MappingError("stock movements differ from frozen sale plan")
    for p in plan:
        if p.warehouse_id != sale.stock_warehouse_id:
            raise MappingError("sale plan warehouse mismatch")
    for r in rows:
        if r.kind != "sale_consumption" or r.qty_micro >= 0 or r.cogs_cents < 0:
            raise MappingError("invalid sale movement")
    return sale, plan, rows


def _refund_rows(s, event):
    tenant = event.tenant_id
    source = _payload(event)
    refund = s.scalar(select(Refund).where(Refund.tenant_id == tenant, Refund.id == event.aggregate_id))
    if (refund is None or event.aggregate_type != "refund" or source.get("refund_id") != refund.id
            or source.get("original_sale_id") != refund.original_sale_id
            or source.get("business_date") != refund.business_date.isoformat()):
        raise MappingError("refund identity mismatch")
    _line_proof(s, tenant, refund.id, source, refund=True)
    originals = list(s.scalars(select(OutboxEvent).where(OutboxEvent.tenant_id == tenant,
        OutboxEvent.type == "pos.sale.completed", OutboxEvent.aggregate_id == refund.original_sale_id)))
    if len(originals) != 1 or originals[0].recorded_seq >= event.recorded_seq:
        raise MappingError("original sale not uniquely proven")
    original = originals[0]
    if event.location_id != original.location_id:
        raise MappingError("refund stock source location mismatch")
    sale, plan, outgoing = _sale_rows(s, original)
    _validate(s, original, sale.business_date, outgoing)
    lines = list(s.execute(select(RefundLine, SaleLine).join(SaleLine, SaleLine.id == RefundLine.sale_line_id)
        .where(RefundLine.tenant_id == tenant, SaleLine.tenant_id == tenant, RefundLine.refund_id == refund.id)))
    if len(lines) != len(source["lines"]) or any(sl.sale_id != sale.id for _, sl in lines):
        raise MappingError("refund line lineage mismatch")
    rows = _movements(s, tenant, "refund", refund.id)
    shares = list(s.scalars(select(LateCostShare).where(
        LateCostShare.tenant_id == tenant, LateCostShare.refund_id == refund.id)))
    expected = []
    matched_shares = set()
    prior = defaultdict(list)
    line_ids = [sl.id for rl, sl in lines if rl.disposition == "restock"]
    if line_ids:
        for movement, sale_line_id in s.execute(select(StockMovement, RefundLine.sale_line_id).join(RefundLine,
                (RefundLine.tenant_id == StockMovement.tenant_id)
                & (RefundLine.refund_id == StockMovement.ref_id)
                & (RefundLine.line_no == StockMovement.ref_line)).where(
                StockMovement.tenant_id == tenant, StockMovement.ref_type == "refund",
                StockMovement.kind == "refund_restock", RefundLine.sale_line_id.in_(line_ids))):
            prior[sale_line_id].append(movement)
    for rl, sl in lines:
        if rl.disposition not in ("restock", "none", "waste"):
            raise MappingError("unknown refund disposition")
        if rl.disposition != "restock":
            continue
        direct = [p for p in plan if p.ref_line == component_ref(sl.line_no) and p.recipe_id is None]
        if len(direct) != 1:
            raise MappingError("restock lacks a uniquely proven direct-item sale")
        p = direct[0]
        out = next(r for r in outgoing if r.ref_line == p.ref_line)
        # Actual ledger order, not refund date or current item cost.
        back = [r for r in rows if r.kind == "refund_restock" and r.ref_line == rl.line_no]
        if len(back) != 1:
            raise MappingError("missing or duplicate refund stock movement")
        b = back[0]
        prev_q, prev_v = 0, 0
        for other in prior[sl.id]:
            if other.id >= b.id:
                continue
            if (other.item_id, other.warehouse_id) != (out.item_id, out.warehouse_id):
                raise MappingError("prior restock source mismatch")
            if other.qty_micro <= 0 or other.value_cents < 0 or other.cogs_cents != -other.value_cents:
                raise MappingError("prior restock cost mismatch")
            prev_q += other.qty_micro
            prev_v += other.value_cents
        qty = rl.quantity * QTY_SCALE
        if prev_q + qty > -out.qty_micro or prev_q < 0 or qty <= 0:
            raise MappingError("refund quantity exceeds original consumption")
        if prev_v != muldiv(out.cogs_cents, prev_q, -out.qty_micro):
            raise MappingError("prior restock cumulative cost mismatch")
        value = muldiv(out.cogs_cents, prev_q + qty, -out.qty_micro) - prev_v
        expected.append(("refund_restock", rl.line_no, out.item_id, out.warehouse_id, qty, value))
        relevant = [x for x in shares if x.sale_id == sale.id and x.sale_ref_line == out.ref_line]
        if any((x.item_id, x.warehouse_id) != (out.item_id, out.warehouse_id) for x in relevant):
            raise MappingError("late cost share source mismatch")
        matched_shares.update(x.id for x in relevant)
        late = -sum(x.amount_cents for x in relevant)
        if late:
            expected.append(("refund_late_cost", rl.line_no, out.item_id, out.warehouse_id, 0, late))
    if matched_shares != {x.id for x in shares} or Counter(expected) != Counter(
            (r.kind, r.ref_line, r.item_id, r.warehouse_id, r.qty_micro, r.value_cents) for r in rows):
        raise MappingError("refund stock evidence differs from original cost or disposition")
    return refund, rows


def _validate(s, event, business_date, rows):
    locations = dict(s.execute(select(Warehouse.id, Warehouse.location_id).where(
        Warehouse.tenant_id == event.tenant_id, Warehouse.id.in_({r.warehouse_id for r in rows}))).all()) if rows else {}
    for r in rows:
        if (locations.get(r.warehouse_id) != event.location_id
                or r.business_date != business_date or r.value_cents != -r.cogs_cents
                or r.negative_stock):
            raise MappingError("unproven inventory cost or location")


def prove_stock(factory, tenant_id: str, event_id: str) -> StockProof:
    """Only recorded, committed movements; no guessed cost or inferred zero."""
    with factory.begin() as s:
        bind_tenant(s, tenant_id)
        return prove_stock_in_session(s, tenant_id, event_id)


def prove_stock_in_session(s, tenant_id: str, event_id: str) -> StockProof:
    """Same proof in the existing tenant-bound read-only trace transaction."""
    row = delivery._queue(s, tenant_id, event_id)
    if row is None:
        raise MappingError("accounting export not proven")
    event = s.scalar(select(OutboxEvent).where(OutboxEvent.tenant_id == tenant_id, OutboxEvent.id == event_id))
    if event.location_id is None:
        raise MappingError("missing event location")
    _applied(s, event)
    if event.type == "pos.sale.completed":
        doc, _, rows = _sale_rows(s, event)
    else:
        doc, rows = _refund_rows(s, event)
    _validate(s, event, doc.business_date, rows)
    return StockProof(event_id, doc.business_date, event.location_id, tuple(
        Movement(r.id, r.kind, r.item_id, r.warehouse_id, r.qty_micro, r.value_cents, r.cogs_cents, r.ref_line)
        for r in rows))


def journal_lines(proof: StockProof, accounts: tuple[StockAccounts, ...]) -> tuple[JournalLine, ...]:
    """Prepare balanced lines, with an explicit chart per historical warehouse.
    Does not issue a posting reference, create a queue row or acknowledge anything.
    """
    chart = {a.warehouse_id: a for a in accounts}
    if len(chart) != len(accounts):
        raise MappingError("duplicate warehouse mapping")
    result = []
    for row in proof.rows:
        a = chart.get(row.warehouse_id)
        if row.value_cents != -row.cogs_cents:
            raise MappingError("unbalanced inventory evidence")
        if (a is None or not a.inventory.strip() or not a.cogs.strip()
                or a.inventory == a.cogs):
            raise MappingError("missing or invalid warehouse accounts")
        dims = (("warehouse_id", str(row.warehouse_id)), ("stock_movement_id", str(row.id)))
        for account, signed in ((a.inventory, row.value_cents), (a.cogs, row.cogs_cents)):
            if signed:
                result.append(JournalLine(account, max(signed, 0), max(-signed, 0), dims))
    return tuple(result)
