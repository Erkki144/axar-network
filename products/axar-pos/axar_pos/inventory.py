"""Inventory and costing (#14): supplier documents → stock → recipe/production
→ sale consumption → COGS, with reconciliation.

Rules (each has a test in ``tests/test_inventory.py``):
- Quantities are integer MICRO base units (``QTY_SCALE``); values are integer
  cents, net of recoverable VAT. No floats anywhere.
- Costing policy: moving weighted average (accepted by the owner 25 Nov, ADR-0011).
  Consuming ``q`` of ``Q`` on hand with value ``V`` costs
  ``half_up(V * q / Q)``; consuming everything costs exactly ``V`` (no
  rounding residue is ever left on an empty balance).
- Stock movements are append-only; a balance row is the locked running total
  of its movements (``reconcile`` proves it). Balances are locked FOR UPDATE
  in a fixed order (item id, warehouse id) to avoid deadlocks.
- A supplier document is posted once: unique (supplier, type, number) plus a
  draft -> posted compare-and-swap. A late invoice never re-posts quantities;
  it posts the price difference, split between the part still in stock and
  the part already consumed (COGS adjustment) — history is never rewritten.
- A menu offer consumes EITHER its recipe ingredients (made to order) OR a
  finished/resale item (e.g. batch-produced) — never both.
- Sales consume stock asynchronously via the ``stock.consume`` event consumer
  (block policy): a sale is never refused because of stock, and stock is
  never consumed twice (inbox + unique movement reference). Negative stock is
  allowed but flagged for reconciliation.
- Refunds do NOT restock automatically (food); explicit disposition later.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import func, select, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import (
    QTY_SCALE,
    Item,
    LateCostShare,
    Location,
    PriceVariance,
    Product,
    ProductionBatch,
    Recipe,
    RecipeLine,
    Register,
    SaleConsumptionPlan,
    StockBalance,
    StockMovement,
    Supplier,
    SupplierDocument,
    SupplierDocumentLine,
    SupplierReturn,
    Warehouse,
)
from .services import Conflict, DomainError, NotFound, set_stock_mode, stock_source

ITEM_KINDS = ("ingredient", "finished", "resale", "packaging")
UOMS = ("kg", "l", "pcs")


def muldiv(a: int, b: int, c: int) -> int:
    """``a * b / c`` rounded half away from zero; exact integers, any sign."""
    if c <= 0:
        raise ValueError("divisor must be positive")
    n = a * b
    q, r = divmod(abs(n), c)
    if 2 * r >= c:
        q += 1
    return q if n >= 0 else -q


class InvalidInventory(DomainError):
    status_code = 422
    code = "invalid_inventory"


class DuplicateDocument(Conflict):
    code = "duplicate_document"


class AlreadyPosted(Conflict):
    code = "already_posted"


# ------------------------------------------------------------- master data


def create_item(s: Session, tenant_id: str, *, sku: str, name: str, kind: str, uom: str) -> Item:
    if kind not in ITEM_KINDS or uom not in UOMS:
        raise InvalidInventory("unknown item kind or unit")
    it = Item(tenant_id=tenant_id, sku=sku, name=name, kind=kind, uom=uom)
    s.add(it)
    try:
        s.flush()          # the caller commits, together with its audit row
    except IntegrityError:
        s.rollback()
        raise Conflict("an item with this SKU exists") from None
    return it


def create_warehouse(s: Session, tenant_id: str, *, location_id: int, code: str, name: str,
                     is_default: bool) -> Warehouse:
    if s.scalar(select(Location.id).where(Location.id == location_id, Location.tenant_id == tenant_id)) is None:
        raise NotFound("location not found")
    if is_default:
        s.execute(update(Warehouse).where(Warehouse.tenant_id == tenant_id, Warehouse.location_id == location_id)
                  .values(is_default=False))
    w = Warehouse(tenant_id=tenant_id, location_id=location_id, code=code, name=name, is_default=is_default)
    s.add(w)
    try:
        s.flush()          # the caller commits, together with its audit row
    except IntegrityError:
        s.rollback()
        raise Conflict("a warehouse with this code exists") from None
    return w


def update_warehouse(s: Session, tenant_id: str, warehouse_id: int, *, name: str | None,
                     make_default: bool) -> tuple[Warehouse, dict]:
    """Rename a warehouse and/or make it the one its place's sales take stock from (the others
    of that place stop being it). A place always keeps exactly one such warehouse, so "not
    the default any more" is said by making another one the default. Returns (warehouse, was)."""
    w = _warehouse(s, tenant_id, warehouse_id)
    was = {"name": w.name, "is_default": w.is_default}
    if name is not None:
        w.name = name
    if make_default and not w.is_default:
        s.execute(update(Warehouse).where(Warehouse.tenant_id == tenant_id, Warehouse.location_id == w.location_id,
                                          Warehouse.id != w.id).values(is_default=False))
        w.is_default = True
    s.flush()
    return w, was


def create_supplier(s: Session, tenant_id: str, *, code: str, name: str) -> Supplier:
    sp = Supplier(tenant_id=tenant_id, code=code, name=name)
    s.add(sp)
    try:
        s.flush()          # the caller commits, together with its audit row
    except IntegrityError:
        s.rollback()
        raise Conflict("a supplier with this code exists") from None
    return sp


def _item(s: Session, tenant_id: str, item_id: int) -> Item:
    it = s.scalar(select(Item).where(Item.id == item_id, Item.tenant_id == tenant_id))
    if it is None:
        raise NotFound(f"item {item_id} not found")
    return it


def _warehouse(s: Session, tenant_id: str, warehouse_id: int) -> Warehouse:
    w = s.scalar(select(Warehouse).where(Warehouse.id == warehouse_id, Warehouse.tenant_id == tenant_id))
    if w is None:
        raise NotFound("warehouse not found")
    return w


# ---------------------------------------------------------- balances (core)


def _lock_balances(s: Session, tenant_id: str, keys: list[tuple[int, int]]) -> dict[tuple[int, int], StockBalance]:
    """Get-or-create and lock balance rows, always in (item, warehouse) order."""
    out = {}
    ins = (postgresql.insert if s.get_bind().dialect.name == "postgresql" else sqlite.insert)(StockBalance)
    for item_id, wh_id in sorted(set(keys)):
        s.execute(ins.values(tenant_id=tenant_id, item_id=item_id, warehouse_id=wh_id, qty_micro=0, value_cents=0,
                             last_unit_cost_micro=0).on_conflict_do_nothing())
        out[(item_id, wh_id)] = s.scalar(
            select(StockBalance).where(StockBalance.item_id == item_id, StockBalance.warehouse_id == wh_id,
                                       StockBalance.tenant_id == tenant_id)
            .with_for_update().execution_options(populate_existing=True))
    return out


def _unit_cost_micro(value_cents: int, qty_micro: int) -> int:
    """Average cost in cents per BASE unit, scaled by 1e6 (e.g. 5 €/kg -> 500_000_000).
    cents/unit = value / (qty_micro / 1e6); scaled by 1e6 -> value * 1e12 / qty_micro."""
    return muldiv(value_cents * QTY_SCALE * QTY_SCALE, 1, qty_micro) if qty_micro > 0 else 0


def _move(s: Session, bal: StockBalance, *, kind: str, qty: int, value: int, cogs: int = 0, ref_type: str,
          ref_id: str, ref_line: int, bdate: date, now: datetime, negative: bool = False) -> StockMovement:
    bal.qty_micro += qty
    bal.value_cents += value
    if bal.qty_micro > 0:
        bal.last_unit_cost_micro = _unit_cost_micro(bal.value_cents, bal.qty_micro)
    m = StockMovement(tenant_id=bal.tenant_id, item_id=bal.item_id, warehouse_id=bal.warehouse_id, kind=kind,
                      qty_micro=qty, value_cents=value, cogs_cents=cogs, ref_type=ref_type, ref_id=ref_id,
                      ref_line=ref_line, negative_stock=negative, business_date=bdate, created_at=now)
    s.add(m)
    return m


def _consume(s: Session, bal: StockBalance, qty: int, *, kind: str, ref_type: str, ref_id: str, ref_line: int,
             bdate: date, now: datetime, to_cogs: bool) -> int:
    """Remove ``qty`` at moving-average cost; returns the cost (cents)."""
    if qty <= 0:
        raise InvalidInventory("quantity must be positive")
    on_hand, value = bal.qty_micro, bal.value_cents
    if on_hand >= qty:
        cost = value if on_hand == qty else muldiv(value, qty, on_hand)
        negative = False
    else:  # allowed, flagged: the available part at average, the rest at last known cost
        cost = _negative_cost(bal, qty)
        negative = True
    _move(s, bal, kind=kind, qty=-qty, value=-cost, cogs=cost if to_cogs else 0, ref_type=ref_type, ref_id=ref_id,
          ref_line=ref_line, bdate=bdate, now=now, negative=negative)
    return cost


def _negative_cost(bal: StockBalance, qty: int) -> int:
    avail = max(bal.qty_micro, 0)
    cost = bal.value_cents if avail > 0 else 0
    short = qty - avail
    # last known unit cost (cents per base unit * 1e6) * short (micro units) / 1e12
    cost += muldiv(bal.last_unit_cost_micro, short, QTY_SCALE * QTY_SCALE)
    return cost


def _stock_changed(s: Session, tenant_id: str, warehouse_id: int, item_ids, ref_type: str, ref_id: str,
                   now: datetime) -> None:
    """Realtime invalidation (same transaction as the movements): screens
    showing these items re-read them through the API."""
    from . import events

    wh = s.get(Warehouse, warehouse_id)
    events.emit(s, tenant_id=tenant_id, type="stock.changed", payload={
        "warehouse_id": warehouse_id, "item_ids": sorted(set(item_ids)), "ref_type": ref_type, "ref_id": ref_id},
        aggregate_type="stock_change", aggregate_id=f"{ref_type}:{ref_id}"[:36], aggregate_version=1, now=now,
        location_id=wh.location_id if wh else None)


# ------------------------------------------------------- supplier documents


@dataclass
class DocLine:
    item_id: int
    qty_micro: int
    net_cents: int
    vat_rate_bp: int
    vat_recoverable: bool = True


def create_document(s: Session, tenant_id: str, *, supplier_id: int, doc_type: str, doc_no: str, doc_date: date,
                    warehouse_id: int, lines: list[DocLine], freight_cents: int, actor: str, now: datetime,
                    matches_document_id: str | None = None) -> SupplierDocument:
    if doc_type not in ("delivery_note", "invoice"):
        raise InvalidInventory("doc_type must be delivery_note or invoice")
    if s.scalar(select(Supplier.id).where(Supplier.id == supplier_id, Supplier.tenant_id == tenant_id)) is None:
        raise NotFound("supplier not found")
    _warehouse(s, tenant_id, warehouse_id)
    if not lines or freight_cents < 0:
        raise InvalidInventory("a document needs lines; freight cannot be negative")
    for ln in lines:
        _item(s, tenant_id, ln.item_id)
        if ln.qty_micro <= 0 or ln.net_cents < 0 or not 0 <= ln.vat_rate_bp <= 10000:
            raise InvalidInventory("invalid line quantity, amount or VAT rate")
    if matches_document_id is not None:
        base = s.scalar(select(SupplierDocument).where(SupplierDocument.id == matches_document_id,
                                                       SupplierDocument.tenant_id == tenant_id))
        if base is None or base.doc_type != "delivery_note" or base.supplier_id != supplier_id:
            raise InvalidInventory("an invoice can only match a delivery note of the same supplier")
        if s.scalar(select(SupplierDocument.id).where(SupplierDocument.tenant_id == tenant_id,
                                                      SupplierDocument.matches_document_id == matches_document_id)):
            raise DuplicateDocument("this delivery note already has an invoice")
    doc = SupplierDocument(id=str(uuid.uuid4()), tenant_id=tenant_id, supplier_id=supplier_id, doc_type=doc_type,
                           doc_no=doc_no.strip(), doc_date=doc_date, warehouse_id=warehouse_id, status="draft",
                           freight_cents=freight_cents, created_by=actor, created_at=now,
                           matches_document_id=matches_document_id)
    doc.lines = [SupplierDocumentLine(tenant_id=tenant_id, line_no=i, item_id=ln.item_id, qty_micro=ln.qty_micro,
                                      net_cents=ln.net_cents, vat_rate_bp=ln.vat_rate_bp,
                                      vat_recoverable=ln.vat_recoverable)
                 for i, ln in enumerate(lines, start=1)]
    s.add(doc)
    try:
        s.commit()
    except IntegrityError:
        s.rollback()
        raise DuplicateDocument("this supplier document number is already registered") from None
    return doc


def _line_costs(doc: SupplierDocument) -> list[int]:
    """Stock cost per line: net (+ non-recoverable VAT) + freight allocated by
    net value with the largest-remainder method (sums exactly)."""
    base = []
    for ln in doc.lines:
        cost = ln.net_cents
        if not ln.vat_recoverable:
            cost += muldiv(ln.net_cents, ln.vat_rate_bp, 10000)
        base.append(cost)
    total = sum(ln.net_cents for ln in doc.lines)
    if not doc.freight_cents or total == 0:
        return base
    shares = [doc.freight_cents * ln.net_cents // total for ln in doc.lines]
    rema = sorted(range(len(shares)), key=lambda i: -(doc.freight_cents * doc.lines[i].net_cents % total))
    for i in rema[: doc.freight_cents - sum(shares)]:
        shares[i] += 1
    return [b + f for b, f in zip(base, shares)]


def post_document(s: Session, tenant_id: str, document_id: str, *, actor: str, now: datetime) -> SupplierDocument:
    """draft -> posted exactly once (compare-and-swap), then stock effects."""
    doc = s.scalar(select(SupplierDocument).where(SupplierDocument.id == document_id,
                                                  SupplierDocument.tenant_id == tenant_id))
    if doc is None:
        raise NotFound("document not found")
    res = s.execute(update(SupplierDocument).where(SupplierDocument.id == document_id, SupplierDocument.status == "draft")
                    .values(status="posted", posted_by=actor, posted_at=now)
                    .execution_options(synchronize_session=False))
    if res.rowcount != 1:
        s.rollback()
        raise AlreadyPosted("this document is already posted")
    bdate = doc.doc_date
    costs = _line_costs(doc)
    # Invoice-based flow (owner decision): an invoice WITHOUT a delivery note is
    # the receipt itself. A delivery note is optional; when an invoice matches
    # a posted delivery note, only the price difference is posted.
    if doc.doc_type == "delivery_note" or doc.matches_document_id is None:
        bals = _lock_balances(s, tenant_id, [(ln.item_id, doc.warehouse_id) for ln in doc.lines])
        for ln, cost in zip(doc.lines, costs):
            _move(s, bals[(ln.item_id, doc.warehouse_id)], kind="receipt", qty=ln.qty_micro, value=cost,
                  ref_type="supplier_document", ref_id=doc.id, ref_line=ln.line_no, bdate=bdate, now=now)
    else:
        for wh_id, item_ids in _post_invoice(s, tenant_id, doc, costs, bdate, now).items():
            if wh_id != doc.warehouse_id:          # goods the invoice followed into another warehouse
                _stock_changed(s, tenant_id, wh_id, item_ids, "supplier_document", doc.id, now)
    _stock_changed(s, tenant_id, doc.warehouse_id, [ln.item_id for ln in doc.lines], "supplier_document", doc.id, now)
    s.commit()
    return s.scalar(select(SupplierDocument).where(SupplierDocument.id == document_id)
                    .execution_options(populate_existing=True))


def _post_invoice(s: Session, tenant_id: str, inv: SupplierDocument, costs: list[int], bdate: date,
                  now: datetime) -> dict[int, list[int]]:
    """An invoice for an already received delivery note: quantities are NOT
    posted again. The cost difference per item follows the received goods
    (owner gate 18.12, ADR-0011): the share still on hand stays in that stock,
    goods moved to another warehouse or into a semi-finished product carry their
    share there, sold goods carry it to COGS. A share that cannot be followed
    with certainty is kept as an open ``PriceVariance`` - never named COGS.
    Past movements are never rewritten. Returns {warehouse: items} whose stock value changed."""
    note = s.scalar(select(SupplierDocument).where(SupplierDocument.id == inv.matches_document_id))
    if note.status != "posted":
        raise InvalidInventory("post the delivery note first")
    received = {}
    for ln, cost in zip(note.lines, _line_costs(note)):
        q, c = received.get(ln.item_id, (0, 0))
        received[ln.item_id] = (q + ln.qty_micro, c + cost)
    invoiced = {}
    for ln, cost in zip(inv.lines, costs):
        q, c = invoiced.get(ln.item_id, (0, 0))
        invoiced[ln.item_id] = (q + ln.qty_micro, c + cost)
    if {k: v[0] for k, v in invoiced.items()} != {k: v[0] for k, v in received.items()}:
        raise InvalidInventory("invoice quantities differ from the delivery note (credit note flow not built yet)")

    def plan(bal_of) -> list[tuple]:
        out: list[tuple] = []
        for item_id in sorted(invoiced):
            diff = invoiced[item_id][1] - received[item_id][1]
            if diff == 0:
                continue
            ins = list(s.scalars(select(StockMovement.id).where(
                StockMovement.tenant_id == tenant_id, StockMovement.kind == "receipt",
                StockMovement.ref_type == "supplier_document", StockMovement.ref_id == note.id,
                StockMovement.item_id == item_id, StockMovement.warehouse_id == note.warehouse_id)))
            _trace_difference(s, tenant_id, item_id, item_id, note.warehouse_id, ins, received[item_id][0], diff,
                              bal_of, out, depth=0)
        return out

    # 1) find every balance the difference reaches, 2) lock them in one ordered call, 3) plan again
    # under the locks; if the trail moved in between, the posting is refused (retry), never guessed.
    first = plan(lambda i, w: s.get(StockBalance, (i, w)) or StockBalance(qty_micro=0, value_cents=0))
    keys = sorted({(p[2], p[3]) for p in first if p[0] in ("stock", "cogs")})
    bals = _lock_balances(s, tenant_id, keys) if keys else {}
    postings = plan(lambda i, w: bals.get((i, w)) or StockBalance(qty_micro=0, value_cents=0))
    if sorted({(p[2], p[3]) for p in postings if p[0] in ("stock", "cogs")}) != keys:
        s.rollback()
        raise Conflict("stock moved while the invoice was posted; retry")
    seq = 0
    for kind, origin, item_id, wh_id, cents, reason, *per_sale in postings:
        if kind == "stock":
            _move(s, bals[(item_id, wh_id)], kind="invoice_adjustment", qty=0, value=cents,
                  ref_type="supplier_document", ref_id=inv.id, ref_line=seq, bdate=bdate, now=now)
        elif kind == "cogs":
            _move(s, bals[(item_id, wh_id)], kind="cogs_adjustment", qty=0, value=0, cogs=cents,
                  ref_type="supplier_document", ref_id=inv.id, ref_line=seq, bdate=bdate, now=now)
            # #198 (PRIME 19.12): remember which sale line carries which part, so a later refund back
            # into stock brings that part back with the goods (restock_for_refund).
            for sale_id, ref_line, ours, others, part in (per_sale[0] if per_sale else []):
                s.add(LateCostShare(tenant_id=tenant_id, document_id=inv.id, refund_id="", sale_id=sale_id,
                                    sale_ref_line=ref_line, item_id=item_id, warehouse_id=wh_id, qty_micro=ours,
                                    others_micro=others, amount_cents=part, created_at=now))
        else:
            s.add(PriceVariance(tenant_id=tenant_id, document_id=inv.id, seq=seq, item_id=origin, at_item_id=item_id,
                                warehouse_id=wh_id, amount_cents=cents, reason=reason, business_date=bdate,
                                created_at=now))
        seq += 1
    touched: dict[int, set[int]] = {}
    for p in postings:
        if p[0] == "stock":
            touched.setdefault(p[3], set()).add(p[2])
    return {w: sorted(i) for w, i in touched.items()}


_TRACE_DEPTH = 4


def _split(amount: int, weights: list[int]) -> list[int]:
    """``amount`` split by ``weights`` with the largest-remainder method (sums exactly, any sign)."""
    total = sum(weights)
    sign = -1 if amount < 0 else 1
    base = [abs(amount) * w // total for w in weights]
    order = sorted(range(len(weights)), key=lambda i: -(abs(amount) * weights[i] % total))
    for i in order[: abs(amount) - sum(base)]:
        base[i] += 1
    return [sign * b for b in base]


def _restocked_sale_line(s: Session, tenant_id: str, m: StockMovement) -> tuple | None:
    """The (sale, ref_line) of the sale movement a ``refund_restock`` movement puts back (#48)."""
    from .models import RefundLine, SaleLine

    row = s.execute(select(SaleLine.sale_id, SaleLine.line_no).join(
        RefundLine, RefundLine.sale_line_id == SaleLine.id).where(
        RefundLine.tenant_id == tenant_id, RefundLine.refund_id == m.ref_id,
        RefundLine.line_no == m.ref_line)).first()
    return (row[0], row[1] * 100) if row else None


def _trace_difference(s: Session, tenant_id: str, origin: int, item_id: int, wh_id: int, in_ids: list[int],
                      qty_in: int, amount: int, bal_of, out: list[tuple], depth: int) -> None:
    """Place ``amount`` (the price difference of ``qty_in`` units that entered (item, wh) through the
    movements ``in_ids``) where those units are now. Appends (kind, origin, item, wh, cents, reason).

    The movements of (item, wh) from the first inflow on are replayed in order, keeping apart the
    units of this inflow ("ours") and any other stock ("others"):

    - an outflow while there is no other stock is certainly ours; while none of ours is left it is
      certainly not ours (review 18.12: A sold to zero before B arrived -> A's difference is COGS,
      not B's stock value; goods moved away and partly back are counted where they are now, per
      warehouse, not by the current balance);
    - an outflow from mixed stock takes the other stock first (ours stays on hand as long as the
      quantity allows), but is marked uncertain;
    - the share of ours still on hand stays in this stock (ADR-0011). The rest follows the outflows
      that took ours: sales -> COGS, a transfer -> the same rule at the other warehouse, a
      production batch -> the same rule on its output. When an uncertain (mixed) outflow took part,
      it is followed only if all of ours left one way;
    - anything else (mixed stock going several ways, supplier return, unexplained quantity, too
      deep) is an open variance with the reason - never a guess, never COGS by default."""
    if amount == 0:
        return
    if not in_ids or qty_in <= 0:
        out.append(("variance", origin, item_id, wh_id, amount, "no_inflow"))
        return
    first = min(in_ids)
    inflows = set(in_ids)
    here = (StockMovement.tenant_id == tenant_id, StockMovement.item_id == item_id,
            StockMovement.warehouse_id == wh_id)
    others = int(s.scalar(select(func.coalesce(func.sum(StockMovement.qty_micro), 0)).where(
        *here, StockMovement.id < first)) or 0)       # PostgreSQL SUM is NUMERIC -> Decimal
    ours = 0
    mixed = False
    unsure_back = False
    dest: dict[tuple, int] = {}
    sold: dict[tuple, list[int]] = {}      # (sale, ref_line) -> [ours taken, others taken, ours back, others back]
    for m in s.scalars(select(StockMovement).where(*here, StockMovement.id >= first).order_by(StockMovement.id)):
        q = m.qty_micro
        if q == 0:
            continue
        if m.id in inflows:
            ours += q
            continue
        if q > 0:
            rec = sold.get(_restocked_sale_line(s, tenant_id, m)) if m.kind == "refund_restock" else None
            if rec is None:              # not from a sale of ours (or before this inflow): other stock
                others += q
                continue
            # AION 20:29 (#198): a refund puts the sale's own units back. Which ones is certain only
            # when that sale took ours alone or others alone; from a mixed sale only the lower bound
            # of ours is counted back, and the rest of the difference stays open ("mixed_refund").
            if rec[0] and rec[1]:
                unsure_back = True
            back_others = min(q, rec[1] - rec[3])
            back_ours = min(q - back_others, rec[0] - rec[2])
            rec[2] += back_ours
            rec[3] += q - back_ours
            ours += back_ours
            others += q - back_ours
            if back_ours:
                dest[("cogs",)] -= back_ours
                if not dest[("cogs",)]:
                    del dest[("cogs",)]
            continue
        take = -q
        if others > 0 and ours > 0:
            mixed = True
        from_others = min(take, max(others, 0))
        from_ours = min(take - from_others, ours)
        others -= take - from_ours                 # beyond ours it is other (or negative) stock
        ours -= from_ours
        if m.kind == "sale_consumption":
            rec = sold.setdefault((m.ref_id, m.ref_line), [0, 0, 0, 0])
            rec[0] += from_ours
            rec[1] += take - from_ours
            if from_ours == 0:
                continue
            key = ("cogs",)
        elif from_ours == 0:
            continue
        elif m.kind == "transfer_out":
            key = ("transfer", m.ref_id)
        elif m.kind == "production_consumption":
            key = ("production", m.ref_id)
        else:
            key = ("other", m.kind)
        dest[key] = dest.get(key, 0) + from_ours
    still = min(max(ours, 0), qty_in)
    to_stock = amount if still == qty_in else muldiv(amount, still, qty_in)
    if to_stock:
        out.append(("stock", origin, item_id, wh_id, to_stock, ""))
    rest = amount - to_stock
    if rest == 0:
        return
    if unsure_back:
        out.append(("variance", origin, item_id, wh_id, rest, "mixed_refund"))
        return
    if depth >= _TRACE_DEPTH:
        out.append(("variance", origin, item_id, wh_id, rest, "too_deep"))
        return
    if not dest or sum(dest.values()) != qty_in - still:
        out.append(("variance", origin, item_id, wh_id, rest, "unexplained"))
        return
    if not mixed or len(dest) == 1:
        keys = sorted(dest)
        shares = dict(zip(keys, _split(rest, [dest[k] for k in keys])))
    else:
        out.append(("variance", origin, item_id, wh_id, rest, "mixed_stock"))
        return
    for key, cents in shares.items():
        if cents == 0:
            continue
        if key[0] == "cogs":
            # the sale lines that still hold units of ours, each with its exact part (sums to ``cents``)
            lines = sorted((k, r[0] - r[2], r[1] - r[3]) for k, r in sold.items() if r[0] - r[2] > 0)
            parts = _split(cents, [ours for _, ours, _ in lines])
            out.append(("cogs", origin, item_id, wh_id, cents, "",
                        [(k[0], k[1], ours, others, part) for (k, ours, others), part in zip(lines, parts)]))
        elif key[0] == "transfer":
            legs = list(s.scalars(select(StockMovement).where(
                StockMovement.tenant_id == tenant_id, StockMovement.kind == "transfer_in",
                StockMovement.ref_type == "transfer", StockMovement.ref_id == key[1],
                StockMovement.item_id == item_id)))
            to_wh = legs[0].warehouse_id if legs else wh_id
            _trace_difference(s, tenant_id, origin, item_id, to_wh, [m.id for m in legs],
                              sum(m.qty_micro for m in legs), cents, bal_of, out, depth + 1)
        elif key[0] == "production":
            made = list(s.scalars(select(StockMovement).where(
                StockMovement.tenant_id == tenant_id, StockMovement.kind == "production_output",
                StockMovement.ref_type == "production", StockMovement.ref_id == key[1])))
            if len(made) != 1:
                out.append(("variance", origin, item_id, wh_id, cents, "production_output"))
                continue
            m = made[0]
            _trace_difference(s, tenant_id, origin, m.item_id, m.warehouse_id, [m.id], m.qty_micro, cents,
                              bal_of, out, depth + 1)
        else:
            out.append(("variance", origin, item_id, wh_id, cents, key[1][:32]))


def price_variances(s: Session, tenant_id: str) -> list[dict]:
    """Open late-invoice differences that need a finance decision (never COGS by default)."""
    rows = s.execute(select(PriceVariance, SupplierDocument.doc_no)
                     .join(SupplierDocument, SupplierDocument.id == PriceVariance.document_id)
                     .where(PriceVariance.tenant_id == tenant_id, SupplierDocument.tenant_id == tenant_id)
                     .order_by(PriceVariance.id))
    return [{"id": v.id, "document_id": v.document_id, "doc_no": doc_no, "seq": v.seq, "item_id": v.item_id,
             "at_item_id": v.at_item_id, "warehouse_id": v.warehouse_id, "amount_cents": v.amount_cents,
             "reason": v.reason, "business_date": v.business_date.isoformat()} for v, doc_no in rows]


def return_to_supplier(s: Session, tenant_id: str, document_id: str, *, item_id: int, qty_micro: int,
                       return_no: str, now: datetime, actor: str | None = None,
                       bdate: date | None = None) -> tuple[SupplierReturn, bool]:
    """Partial return of received goods at current average cost.

    The return note number is stored and is the idempotency key: the same (document, number,
    item) again returns the first return (created=False) and moves nothing; the same number
    with another quantity is refused."""
    return_no = return_no.strip()
    if not return_no:
        raise InvalidInventory("return number is required")
    doc = s.scalar(select(SupplierDocument).where(SupplierDocument.id == document_id,
                                                  SupplierDocument.tenant_id == tenant_id))
    if doc is None or doc.status != "posted" or (doc.doc_type == "invoice" and doc.matches_document_id):
        raise InvalidInventory("returns are made against the posted receipt document")

    def same() -> SupplierReturn | None:
        return s.scalar(select(SupplierReturn).where(
            SupplierReturn.tenant_id == tenant_id, SupplierReturn.document_id == document_id,
            SupplierReturn.return_no == return_no, SupplierReturn.item_id == item_id))

    def replay(r: SupplierReturn) -> tuple[SupplierReturn, bool]:
        if r.qty_micro != qty_micro:
            raise Conflict("this return number is already used for this item with another quantity")
        return r, False

    if (r := same()) is not None:
        return replay(r)
    received = sum(ln.qty_micro for ln in doc.lines if ln.item_id == item_id)
    returned = s.scalar(select(func.coalesce(func.sum(-StockMovement.qty_micro), 0)).where(
        StockMovement.tenant_id == tenant_id, StockMovement.kind == "supplier_return",
        StockMovement.ref_type == "supplier_document", StockMovement.ref_id == document_id,
        StockMovement.item_id == item_id)) or 0
    if qty_micro <= 0 or returned + qty_micro > received:
        raise InvalidInventory("cannot return more than was received on this document")
    bal = _lock_balances(s, tenant_id, [(item_id, doc.warehouse_id)])[(item_id, doc.warehouse_id)]
    n = s.scalar(select(func.count()).select_from(StockMovement).where(
        StockMovement.tenant_id == tenant_id, StockMovement.kind == "supplier_return",
        StockMovement.ref_id == document_id)) or 0
    day = bdate or now.date()
    cost = _consume(s, bal, qty_micro, kind="supplier_return", ref_type="supplier_document", ref_id=document_id,
                    ref_line=1000 + n, bdate=day, now=now, to_cogs=False)
    r = SupplierReturn(tenant_id=tenant_id, document_id=document_id, return_no=return_no, item_id=item_id,
                       qty_micro=qty_micro, value_cents=cost, ref_line=1000 + n, business_date=day,
                       returned_by=actor, created_at=now)
    s.add(r)
    _stock_changed(s, tenant_id, doc.warehouse_id, [item_id], "supplier_return", document_id, now)
    try:
        s.commit()
    except IntegrityError:
        s.rollback()
        if (r := same()) is not None:       # the same return arrived twice at once: one of them wins
            return replay(r)
        raise Conflict("concurrent return; retry") from None
    return r, True


def supplier_returns(s: Session, tenant_id: str) -> dict[str, list[dict]]:
    """Every return to a supplier, by receipt document, oldest first."""
    rows = s.execute(select(SupplierReturn, Item).join(Item, Item.id == SupplierReturn.item_id).where(
        SupplierReturn.tenant_id == tenant_id).order_by(SupplierReturn.id)).all()
    out: dict[str, list[dict]] = {}
    for r, it in rows:
        out.setdefault(r.document_id, []).append(
            {"return_no": r.return_no, "item_id": r.item_id, "name": it.name, "uom": it.uom,
             "qty_micro": r.qty_micro, "value_cents": r.value_cents, "business_date": r.business_date.isoformat(),
             "returned_by": r.returned_by})
    return out


# ------------------------------------------------------------- transfers (#14)


@dataclass
class TransferLine:
    item_id: int
    qty_micro: int


def _transfer_out(s: Session, tenant_id: str, key: str) -> dict | None:
    rows = s.execute(select(StockMovement, Item).join(Item, Item.id == StockMovement.item_id).where(
        StockMovement.tenant_id == tenant_id, StockMovement.ref_type == "transfer", StockMovement.ref_id == key)
        .order_by(StockMovement.ref_line, StockMovement.qty_micro)).all()
    if not rows:
        return None
    outs = [m for m, _ in rows if m.kind == "transfer_out"]
    ins = [m for m, _ in rows if m.kind == "transfer_in"]
    names = {it.id: (it.sku, it.name, it.uom) for _, it in rows}
    return {"id": key, "from_warehouse_id": outs[0].warehouse_id, "to_warehouse_id": ins[0].warehouse_id,
            "business_date": outs[0].business_date.isoformat(), "created_at": outs[0].created_at.isoformat(),
            "value_cents": sum(-m.value_cents for m in outs),
            "lines": [{"line_no": m.ref_line, "item_id": m.item_id, "sku": names[m.item_id][0],
                       "name": names[m.item_id][1], "uom": names[m.item_id][2], "qty_micro": -m.qty_micro,
                       "value_cents": -m.value_cents} for m in outs]}


def transfer(s: Session, tenant_id: str, *, from_warehouse_id: int, to_warehouse_id: int,
             lines: list[TransferLine], key: str, now: datetime,
             before_commit: Callable[[int], None] | None = None) -> tuple[dict, bool]:
    """#14: move goods between two warehouses of the tenant at moving-average cost.

    Both legs are written in one transaction; stock value is conserved and nothing goes to COGS.
    A transfer never makes the source negative. Idempotent per key (the movements' ref_id):
    the same key with the same body returns the first result, with another body it is refused.
    Returns (transfer, created)."""
    want = sorted((ln.item_id, ln.qty_micro) for ln in lines)
    done = _transfer_out(s, tenant_id, key)
    if done is not None:
        same = (done["from_warehouse_id"], done["to_warehouse_id"],
                sorted((x["item_id"], x["qty_micro"]) for x in done["lines"]))
        if same != (from_warehouse_id, to_warehouse_id, want):
            raise Conflict("this Idempotency-Key was used for another transfer")
        return done, False
    if from_warehouse_id == to_warehouse_id:
        raise InvalidInventory("choose two different warehouses")
    if not lines or len({ln.item_id for ln in lines}) != len(lines) or any(ln.qty_micro <= 0 for ln in lines):
        raise InvalidInventory("each item once, with a positive quantity")
    _warehouse(s, tenant_id, from_warehouse_id)
    _warehouse(s, tenant_id, to_warehouse_id)
    for ln in lines:
        _item(s, tenant_id, ln.item_id)
    bals = _lock_balances(s, tenant_id, [(ln.item_id, w) for ln in lines for w in (from_warehouse_id, to_warehouse_id)])
    short = [ln.item_id for ln in lines if bals[(ln.item_id, from_warehouse_id)].qty_micro < ln.qty_micro]
    if short:
        s.rollback()
        raise InvalidInventory(f"not enough stock to move for item(s) {', '.join(map(str, short))}")
    total = 0
    for i, ln in enumerate(lines, start=1):
        cost = _consume(s, bals[(ln.item_id, from_warehouse_id)], ln.qty_micro, kind="transfer_out",
                        ref_type="transfer", ref_id=key, ref_line=i, bdate=now.date(), now=now, to_cogs=False)
        _move(s, bals[(ln.item_id, to_warehouse_id)], kind="transfer_in", qty=ln.qty_micro, value=cost,
              ref_type="transfer", ref_id=key, ref_line=i, bdate=now.date(), now=now)
        total += cost
    if before_commit:
        before_commit(total)          # e.g. the audit row: same transaction as the movements
    ids = [ln.item_id for ln in lines]
    _stock_changed(s, tenant_id, from_warehouse_id, ids, "transfer_out", key, now)
    _stock_changed(s, tenant_id, to_warehouse_id, ids, "transfer_in", key, now)
    try:
        s.commit()
    except IntegrityError:
        s.rollback()          # the same key won a race: answer with that transfer
        again = _transfer_out(s, tenant_id, key)
        if again is None:
            raise
        return transfer(s, tenant_id, from_warehouse_id=from_warehouse_id, to_warehouse_id=to_warehouse_id,
                        lines=lines, key=key, now=now, before_commit=before_commit)
    return _transfer_out(s, tenant_id, key), True


def list_transfers(s: Session, tenant_id: str, limit: int = 50) -> list[dict]:
    keys = s.execute(select(StockMovement.ref_id, func.max(StockMovement.id).label("m")).where(
        StockMovement.tenant_id == tenant_id, StockMovement.kind == "transfer_out")
        .group_by(StockMovement.ref_id).order_by(func.max(StockMovement.id).desc()).limit(limit)).all()
    return [_transfer_out(s, tenant_id, k) for k, _ in keys]


# ------------------------------------------------------------- recipes


def set_recipe(s: Session, tenant_id: str, *, product_id: int | None, output_item_id: int | None,
               lines: list[tuple[int, int]], yield_micro: int, valid_from: date, now: datetime) -> Recipe:
    """New version of a menu-offer recipe (per portion) or a batch recipe."""
    if (product_id is None) == (output_item_id is None):
        raise InvalidInventory("a recipe is either for a menu offer or produces an item")
    if not lines or yield_micro <= 0 or any(q <= 0 for _, q in lines):
        raise InvalidInventory("recipe lines and yield must be positive")
    for item_id, _ in lines:
        _item(s, tenant_id, item_id)
        if output_item_id is not None and item_id == output_item_id:
            raise InvalidInventory("a recipe cannot consume its own output")
    if product_id is not None:
        p = s.scalar(select(Product).where(Product.id == product_id, Product.tenant_id == tenant_id))
        if p is None:
            raise NotFound("product not found")
        if p.stock_mode == "item":
            raise InvalidInventory("this offer sells a stocked item; it cannot also consume a recipe")
        if p.stock_mode != "recipe":
            set_stock_mode(s, tenant_id, p, "recipe", None, now)
        key = Recipe.product_id == product_id
    else:
        _item(s, tenant_id, output_item_id)
        key = Recipe.output_item_id == output_item_id
    version = (s.scalar(select(func.coalesce(func.max(Recipe.version), 0)).where(
        Recipe.tenant_id == tenant_id, key)) or 0) + 1
    r = Recipe(tenant_id=tenant_id, product_id=product_id, output_item_id=output_item_id, version=version,
               valid_from=valid_from, yield_micro=yield_micro, created_at=now)
    r.lines = [RecipeLine(tenant_id=tenant_id, item_id=i, qty_micro=q) for i, q in lines]
    s.add(r)
    s.flush()              # the caller commits, together with its audit row
    return r


def sell_item(s: Session, tenant_id: str, *, product_id: int, item_id: int | None, now: datetime,
              as_resale: bool = False) -> tuple[Product, dict | None]:
    """The offer consumes ONE piece of a finished/resale item per sale unit.

    ``item_id`` None removes the link: the offer goes back to its recipe, if it has one, else to
    "not tracked". ``as_resale`` also turns an ingredient into resale goods (the office made every
    new item an ingredient before 15.12). Does not commit; returns the product and what changed
    (None when it was already so)."""
    from . import catalog

    p = s.scalar(select(Product).where(Product.id == product_id, Product.tenant_id == tenant_id).with_for_update())
    if p is None:
        raise NotFound("product not found")
    before = {"mode": p.stock_mode, "item": p.stock_item_id}
    if item_id is None:
        if p.stock_mode != "item":
            return p, None
        has_recipe = s.scalar(select(Recipe.id).where(Recipe.tenant_id == tenant_id,
                                                      Recipe.product_id == product_id).limit(1)) is not None
        set_stock_mode(s, tenant_id, p, "recipe" if has_recipe else "none", None, now)
    else:
        it = _item(s, tenant_id, item_id)
        if it.uom != "pcs":
            raise InvalidInventory("only items counted in pieces can be sold one to one; use a recipe instead")
        if it.kind not in ("finished", "resale"):
            if not (as_resale and it.kind == "ingredient"):
                raise InvalidInventory("only finished or resale items can be sold directly")
            it.kind = "resale"
        if before == {"mode": "item", "item": item_id}:
            return p, None
        set_stock_mode(s, tenant_id, p, "item", item_id, now)
    p.version += 1
    catalog._emit_product(s, p, now, "updated")        # the tills re-read it (refund choices depend on it)
    return p, {"product_id": p.id, "before": before, "after": {"mode": p.stock_mode, "item": p.stock_item_id}}


def recipe_for(s: Session, tenant_id: str, *, product_id: int | None = None, output_item_id: int | None = None,
               on: date) -> Recipe | None:
    key = Recipe.product_id == product_id if product_id is not None else Recipe.output_item_id == output_item_id
    return s.scalar(select(Recipe).where(Recipe.tenant_id == tenant_id, key, Recipe.valid_from <= on)
                    .order_by(Recipe.valid_from.desc(), Recipe.version.desc()).limit(1))


def recipe_cost(s: Session, tenant_id: str, recipe: Recipe, warehouse_id: int) -> int:
    """Theoretical cost of one recipe batch/portion at current average costs."""
    total = 0
    for ln in recipe.lines:
        bal = s.get(StockBalance, (ln.item_id, warehouse_id))
        unit = bal.last_unit_cost_micro if bal else 0
        total += muldiv(unit, ln.qty_micro, QTY_SCALE * QTY_SCALE)
    return total


# ----------------------------------------------------------- production


def _same_batch(s: Session, b: ProductionBatch, output_item_id: int, warehouse_id: int, batches: int) -> bool:
    r = s.get(Recipe, b.recipe_id)
    return (b.output_item_id, b.warehouse_id, b.output_qty_micro) == (output_item_id, warehouse_id,
                                                                      r.yield_micro * batches)


def produce(s: Session, tenant_id: str, *, output_item_id: int, warehouse_id: int, batches: int,
            idempotency_key: str, actor: str, now: datetime,
            bdate: date | None = None,
            before_commit: Callable[[ProductionBatch], None] | None = None) -> tuple[ProductionBatch, bool]:
    """Consume ingredients and book the output at exactly their cost, in one
    transaction. Idempotent per key: the same key and body answer with the first batch
    (``created`` False); the same key with another body is refused (409), never booked."""
    bdate = bdate or now.date()
    existing = s.scalar(select(ProductionBatch).where(ProductionBatch.tenant_id == tenant_id,
                                                      ProductionBatch.idempotency_key == idempotency_key))
    if existing is not None:
        if not _same_batch(s, existing, output_item_id, warehouse_id, batches):
            raise Conflict("this Idempotency-Key was used for another production batch")
        return existing, False
    if batches <= 0:
        raise InvalidInventory("batches must be positive")
    _warehouse(s, tenant_id, warehouse_id)
    _item(s, tenant_id, output_item_id)
    recipe = recipe_for(s, tenant_id, output_item_id=output_item_id, on=bdate)
    if recipe is None:
        raise InvalidInventory("no batch recipe for this item")
    batch_id = str(uuid.uuid4())
    keys = [(ln.item_id, warehouse_id) for ln in recipe.lines] + [(output_item_id, warehouse_id)]
    bals = _lock_balances(s, tenant_id, keys)
    cost = 0
    for i, ln in enumerate(recipe.lines, start=1):
        cost += _consume(s, bals[(ln.item_id, warehouse_id)], ln.qty_micro * batches, kind="production_consumption",
                         ref_type="production", ref_id=batch_id, ref_line=i, bdate=bdate, now=now,
                         to_cogs=False)
    out_qty = recipe.yield_micro * batches
    _move(s, bals[(output_item_id, warehouse_id)], kind="production_output", qty=out_qty, value=cost,
          ref_type="production", ref_id=batch_id, ref_line=0, bdate=bdate, now=now)
    b = ProductionBatch(id=batch_id, tenant_id=tenant_id, recipe_id=recipe.id, warehouse_id=warehouse_id,
                        output_item_id=output_item_id, output_qty_micro=out_qty, cost_cents=cost,
                        idempotency_key=idempotency_key, created_by=actor, created_at=now)
    s.add(b)
    if before_commit:
        before_commit(b)              # e.g. the audit row: same transaction as the movements
    _stock_changed(s, tenant_id, warehouse_id, [k[0] for k in keys], "production", batch_id, now)
    try:
        s.commit()
    except IntegrityError:
        s.rollback()
        again = s.scalar(select(ProductionBatch).where(ProductionBatch.tenant_id == tenant_id,
                                                       ProductionBatch.idempotency_key == idempotency_key))
        if again is None:
            raise
        if not _same_batch(s, again, output_item_id, warehouse_id, batches):
            raise Conflict("this Idempotency-Key was used for another production batch") from None
        return again, False
    return b, True


def batch_out(s: Session, b: ProductionBatch) -> dict:
    it, r = s.get(Item, b.output_item_id), s.get(Recipe, b.recipe_id)
    short = s.scalar(select(func.count()).select_from(StockMovement).where(
        StockMovement.tenant_id == b.tenant_id, StockMovement.ref_type == "production",
        StockMovement.ref_id == b.id, StockMovement.negative_stock.is_(True))) or 0
    return {"id": b.id, "output_item_id": b.output_item_id, "name": it.name, "uom": it.uom,
            "warehouse_id": b.warehouse_id, "batches": b.output_qty_micro // r.yield_micro,
            "recipe_version": r.version, "output_qty_micro": b.output_qty_micro, "cost_cents": b.cost_cents,
            "unit_cost_cents": muldiv(b.cost_cents, QTY_SCALE, b.output_qty_micro),
            "short_ingredients": short, "created_by": b.created_by, "created_at": b.created_at.isoformat()}


def list_production(s: Session, tenant_id: str, limit: int = 50) -> list[dict]:
    rows = s.scalars(select(ProductionBatch).where(ProductionBatch.tenant_id == tenant_id)
                     .order_by(ProductionBatch.created_at.desc(), ProductionBatch.id).limit(limit))
    return [batch_out(s, b) for b in rows]


# ------------------------------------------------- sale consumption (consumer)


def consume_for_sale(s: Session, tenant_id: str, *, sale_id: str, register_id: int, business_date: date,
                     lines: list[tuple[str, int]], now: datetime) -> int:
    """Called by the ``stock.consume`` consumer inside its transaction.
    ``lines`` = [(sku, quantity)]. Returns the COGS posted (cents)."""
    from .models import Sale

    reg = s.scalar(select(Register).where(Register.id == register_id, Register.tenant_id == tenant_id))
    sale = s.scalar(select(Sale).where(Sale.id == sale_id, Sale.tenant_id == tenant_id))
    if sale is not None and sale.stock_warehouse_id is not None:
        # #69: the sale fixed its source when it was made; a later „Müük võtab siit“ change
        # (or a retry after one) does not decide again. It must still be this company's
        # warehouse at the register's place, otherwise stop instead of moving the wrong stock.
        wh = s.scalar(select(Warehouse).where(Warehouse.id == sale.stock_warehouse_id,
                                              Warehouse.tenant_id == tenant_id))
        if wh is None or reg is None or wh.location_id != reg.location_id:
            raise InvalidInventory(f"sale {sale_id}: its warehouse {sale.stock_warehouse_id} "
                                   f"is not at the place of register {register_id}")
    else:  # sales made before 0033, or when the place had no sales warehouse yet
        wh = s.scalar(select(Warehouse).where(Warehouse.tenant_id == tenant_id,
                                              Warehouse.location_id == reg.location_id,
                                              Warehouse.is_default.is_(True))) if reg else None
    if sale is not None and sale.consumption_planned:
        # #69 part 2 (V03): the sale fixed item, quantity, recipe version and warehouse in its own
        # transaction. Apply exactly that; a later recipe, stock-mode or variant change does not count.
        rows = s.scalars(select(SaleConsumptionPlan).where(SaleConsumptionPlan.tenant_id == tenant_id,
                                                           SaleConsumptionPlan.sale_id == sale_id)
                         .order_by(SaleConsumptionPlan.ref_line, SaleConsumptionPlan.item_id)).all()
        if not rows:
            return 0
        whs = {r.warehouse_id for r in rows}
        wh = s.scalar(select(Warehouse).where(Warehouse.id == rows[0].warehouse_id, Warehouse.tenant_id == tenant_id))
        if (len(whs) != 1 or wh is None or wh.id != sale.stock_warehouse_id or reg is None
                or wh.location_id != reg.location_id):
            # the plan must agree with the sale's own warehouse and the register's place
            raise InvalidInventory(f"sale {sale_id}: its consumption plan does not match its warehouse "
                                   f"{sale.stock_warehouse_id} at the place of register {register_id}")
        plan = [(r.ref_line, r.item_id, r.qty_micro) for r in rows]
    else:
        plan = [(ref, item, q) for ref, item, q, _r in _resolve_consumption(
            s, tenant_id, lines=lines, business_date=business_date, wh=wh, register_id=register_id)]
    if not plan:
        return 0
    bals = _lock_balances(s, tenant_id, [(item_id, wh.id) for _, item_id, _ in plan])
    total = 0
    for ref_line, item_id, q in plan:
        total += _consume(s, bals[(item_id, wh.id)], q, kind="sale_consumption", ref_type="sale", ref_id=sale_id,
                          ref_line=ref_line, bdate=business_date, now=now, to_cogs=True)
    _stock_changed(s, tenant_id, wh.id, [i for _, i, _ in plan], "sale", sale_id, now)
    return total


def _resolve_consumption(s: Session, tenant_id: str, *, lines: list[tuple[str, int]], business_date: date,
                         wh, register_id: int) -> list[tuple[int, int, int, "Recipe | None"]]:
    """What the sale lines take from stock: [(ref_line, item_id, qty_micro, recipe or None)].
    ref_line = line_no * 100 (+ recipe line j). Raises InvalidInventory when it cannot be decided."""
    plan: list[tuple[int, int, int, Recipe | None]] = []
    for line_no, (sku, qty) in enumerate(lines, start=1):
        p = s.scalar(select(Product).where(Product.tenant_id == tenant_id, Product.sku == sku))
        if p is not None:
            p = stock_source(s, tenant_id, p)      # a variant without its own recipe follows its base
        if p is None or p.stock_mode == "none":
            continue
        if wh is None:
            raise InvalidInventory(f"no default warehouse for the location of register {register_id}")
        if p.stock_mode == "item":
            plan.append((line_no * 100, p.stock_item_id, qty * QTY_SCALE, None))
        else:
            r = recipe_for(s, tenant_id, product_id=p.id, on=business_date)
            if r is None:
                raise InvalidInventory(f"no recipe valid on {business_date} for {sku}")
            for j, rl in enumerate(r.lines, start=1):
                plan.append((line_no * 100 + j, rl.item_id, rl.qty_micro * qty, r))
    return plan


def resolve_consumption_plan(s: Session, tenant_id: str, *, warehouse_id: int | None, business_date: date,
                             register_id: int, lines: list[tuple[str, int]]) -> list[tuple] | None:
    """#69 part 2 (V03), step 1 - READS ONLY, called by the sale BEFORE it takes the drawer and
    receipt-counter locks (#60 11.12: nothing is read inside that window).

    Resolves what the sale will take from stock with the setup valid now (stock mode, variant
    source, recipe version) from the sale's warehouse: [(ref_line, item_id, qty_micro, recipe_id,
    recipe_version)]. None when it cannot be decided now (no recipe valid yet, no sales warehouse):
    the sale is NOT blocked, it stays unplanned and the consumer resolves as before."""
    try:
        plan = _resolve_consumption(s, tenant_id, lines=lines, business_date=business_date,
                                    wh=warehouse_id, register_id=register_id)
    except InvalidInventory:
        return None
    return [(ref, item, q, r.id if r else None, r.version if r else None) for ref, item, q, r in plan]


def store_consumption_plan(s: Session, tenant_id: str, sale, plan: list[tuple] | None, now: datetime) -> bool:
    """Step 2 - WRITES ONLY, inside the sale transaction before the sale is flushed: the plan rows
    (append-only) and ``sale.consumption_planned``. The stock consumer later applies exactly these."""
    if plan is None:
        return False
    # ref_line is unique per row (line_no*100 + recipe line), so every row is one future movement.
    s.add_all(SaleConsumptionPlan(tenant_id=tenant_id, sale_id=sale.id, ref_line=ref, item_id=item,
                                  warehouse_id=sale.stock_warehouse_id, qty_micro=q, recipe_id=rid,
                                  recipe_version=rver, created_at=now)
              for ref, item, q, rid, rver in plan if q > 0)
    sale.consumption_planned = True
    return True

def restock_for_refund(s: Session, tenant_id: str, *, refund_id: str, now: datetime) -> int:
    """#48: refund lines with disposition "restock" (sealed resale goods only,
    enforced when the refund is made) go back into the warehouse they left,
    at the cost they left with, and that cost leaves COGS again.

    Called by the ``stock.consume`` consumer for ``pos.refund.completed``.
    Events are applied in commit order, so the sale's consumption is already
    there. Idempotent: the unique movement reference (refund, line, item).
    A sale that never took the item from stock (it was not stock-tracked
    then) has nothing to put back: skipped, and reconciliation R9 shows it.
    Returns the value restocked (cents)."""
    from .models import Refund, RefundLine, SaleLine

    refund = s.scalar(select(Refund).where(Refund.id == refund_id, Refund.tenant_id == tenant_id))
    if refund is None:
        return 0
    rows = s.execute(select(RefundLine, SaleLine).join(SaleLine, SaleLine.id == RefundLine.sale_line_id)
                     .where(RefundLine.refund_id == refund_id, RefundLine.tenant_id == tenant_id,
                            RefundLine.disposition == "restock").order_by(RefundLine.line_no)).all()
    total, touched = 0, {}
    for rl, sl in rows:
        out = s.scalar(select(StockMovement).where(
            StockMovement.tenant_id == tenant_id, StockMovement.kind == "sale_consumption",
            StockMovement.ref_type == "sale", StockMovement.ref_id == sl.sale_id,
            StockMovement.ref_line == sl.line_no * 100))
        if out is None or out.qty_micro >= 0:
            continue
        qty = rl.quantity * QTY_SCALE
        cost = muldiv(out.cogs_cents, qty, -out.qty_micro)          # the unit cost it left with
        bal = _lock_balances(s, tenant_id, [(out.item_id, out.warehouse_id)])[(out.item_id, out.warehouse_id)]
        _move(s, bal, kind="refund_restock", qty=qty, value=cost, cogs=-cost, ref_type="refund", ref_id=refund_id,
              ref_line=rl.line_no, bdate=refund.business_date, now=now)
        late = _late_cost_back(s, tenant_id, refund_id=refund_id, sale_id=sl.sale_id, ref_line=out.ref_line,
                               qty=qty, item_id=out.item_id, wh_id=out.warehouse_id, now=now)
        if late:
            _move(s, bal, kind="refund_late_cost", qty=0, value=late, cogs=-late, ref_type="refund",
                  ref_id=refund_id, ref_line=rl.line_no, bdate=refund.business_date, now=now)
        touched.setdefault(out.warehouse_id, []).append(out.item_id)
        total += cost + late
    for wh_id, items in touched.items():
        _stock_changed(s, tenant_id, wh_id, items, "refund", refund_id, now)
    return total


def _late_cost_back(s: Session, tenant_id: str, *, refund_id: str, sale_id: str, ref_line: int, qty: int,
                    item_id: int, wh_id: int, now: datetime) -> int:
    """#198 (PRIME 19.12): a late invoice booked part of its difference as COGS on this sale line
    (``LateCostShare``). ``qty`` units of the line come back into stock: bring their part back.

    Per invoice, the units back are counted against the other units the line took first, so from a
    mixed sale only what is certainly the invoiced goods comes back (the same rule as the invoice
    trace); the rest stays where the invoice put it. Rounding is cumulative (#195): after n of the N
    units the total back is round(share * n / N), so the last unit closes the share to the cent, also
    for a negative difference. Appends one row per invoice; returns the cents back."""
    acc: dict[str, list[int]] = {}       # invoice -> [ours sold, others taken, amount, ours back, others back, back]
    for r in s.scalars(select(LateCostShare).where(LateCostShare.tenant_id == tenant_id,
                                                   LateCostShare.sale_id == sale_id,
                                                   LateCostShare.sale_ref_line == ref_line)
                       .order_by(LateCostShare.id)):
        x = acc.setdefault(r.document_id, [0, 0, 0, 0, 0, 0])
        if r.refund_id:
            x[3] -= r.qty_micro
            x[4] -= r.others_micro
            x[5] -= r.amount_cents
        else:
            x[0] += r.qty_micro
            x[1] += r.others_micro
            x[2] += r.amount_cents
    total = 0
    for document_id in sorted(acc):
        ours, others, amount, ours_back, others_back, back = acc[document_id]
        back_others = min(qty, max(others - others_back, 0))
        back_ours = min(qty - back_others, ours - ours_back)
        if ours <= 0 or (back_ours <= 0 and back_others <= 0):
            continue
        # cumulative rounding (#195): after n of N units the total back is round(amount * n / N)
        n = ours_back + back_ours
        part = (amount if n == ours else muldiv(amount, n, ours)) - back
        s.add(LateCostShare(tenant_id=tenant_id, document_id=document_id, refund_id=refund_id, sale_id=sale_id,
                            sale_ref_line=ref_line, item_id=item_id, warehouse_id=wh_id, qty_micro=-back_ours,
                            others_micro=-back_others, amount_cents=-part, created_at=now))
        total += part
    return total


# ------------------------------------------------------ reports & reconciliation


def stock(s: Session, tenant_id: str) -> list[dict]:
    rows = s.execute(select(StockBalance, Item).join(Item, Item.id == StockBalance.item_id)
                     .where(StockBalance.tenant_id == tenant_id).order_by(Item.sku, StockBalance.warehouse_id))
    return [{"item_id": it.id, "sku": it.sku, "name": it.name, "uom": it.uom, "warehouse_id": b.warehouse_id,
             "qty_micro": b.qty_micro, "value_cents": b.value_cents,
             "unit_cost_micro": b.last_unit_cost_micro, "negative": b.qty_micro < 0} for b, it in rows]


def stock_card(s: Session, tenant_id: str, item_id: int) -> list[dict]:
    _item(s, tenant_id, item_id)
    rows = s.scalars(select(StockMovement).where(StockMovement.tenant_id == tenant_id,
                                                 StockMovement.item_id == item_id).order_by(StockMovement.id))
    return [{"id": m.id, "kind": m.kind, "qty_micro": m.qty_micro, "value_cents": m.value_cents,
             "cogs_cents": m.cogs_cents, "ref_type": m.ref_type, "ref_id": m.ref_id, "ref_line": m.ref_line,
             "negative_stock": m.negative_stock, "business_date": m.business_date.isoformat(),
             "warehouse_id": m.warehouse_id} for m in rows]


def cogs(s: Session, tenant_id: str, business_date: date | None = None) -> int:
    q = select(func.coalesce(func.sum(StockMovement.cogs_cents), 0)).where(StockMovement.tenant_id == tenant_id)
    if business_date is not None:
        q = q.where(StockMovement.business_date == business_date)
    return s.scalar(q) or 0


def reconcile(s: Session, tenant_id: str) -> dict:
    """Every balance must equal the sum of its movements; flags negative stock.

    Both sides are compared (AION 17.12): balances are never deleted, so movements without a
    balance row are a fault even when they sum to zero ("balance": None); a balance without
    movements is a fault unless it is an untouched zero row (locked, then nothing moved)."""
    sums = {(i, w): (q, v) for i, w, q, v in s.execute(
        select(StockMovement.item_id, StockMovement.warehouse_id, func.sum(StockMovement.qty_micro),
               func.sum(StockMovement.value_cents))
        .where(StockMovement.tenant_id == tenant_id).group_by(StockMovement.item_id, StockMovement.warehouse_id))}
    mismatches, negative, seen = [], [], set()
    for b in s.scalars(select(StockBalance).where(StockBalance.tenant_id == tenant_id)):
        seen.add((b.item_id, b.warehouse_id))
        q, v = sums.get((b.item_id, b.warehouse_id), (0, 0))
        if (int(q), int(v)) != (b.qty_micro, b.value_cents):
            mismatches.append({"item_id": b.item_id, "warehouse_id": b.warehouse_id,
                               "balance": [b.qty_micro, b.value_cents], "movements": [int(q), int(v)]})
        if b.qty_micro < 0:
            negative.append({"item_id": b.item_id, "warehouse_id": b.warehouse_id, "qty_micro": b.qty_micro})
    for (i, w), (q, v) in sorted(sums.items()):
        if (i, w) not in seen:
            mismatches.append({"item_id": i, "warehouse_id": w, "balance": None, "movements": [int(q), int(v)]})
    value = s.scalar(select(func.coalesce(func.sum(StockBalance.value_cents), 0))
                     .where(StockBalance.tenant_id == tenant_id)) or 0
    open_variance = s.scalar(select(func.coalesce(func.sum(PriceVariance.amount_cents), 0))
                             .where(PriceVariance.tenant_id == tenant_id)) or 0
    return {"ok": not mismatches, "mismatches": mismatches, "negative_stock": negative,
            "stock_value_cents": value, "cogs_cents": cogs(s, tenant_id),
            "price_variance_open_cents": int(open_variance)}


# ------------------------------------------------------------- read models for the UI


def document_total(doc: SupplierDocument) -> dict:
    net = sum(ln.net_cents for ln in doc.lines)
    vat = sum(muldiv(ln.net_cents, ln.vat_rate_bp, 10000) for ln in doc.lines)
    return {"net_cents": net, "vat_cents": vat, "gross_cents": net + vat, "freight_cents": doc.freight_cents}


def list_documents(s: Session, tenant_id: str, status: str | None = None) -> list[SupplierDocument]:
    q = select(SupplierDocument).where(SupplierDocument.tenant_id == tenant_id)
    if status:
        q = q.where(SupplierDocument.status == status)
    return list(s.scalars(q.order_by(SupplierDocument.status, SupplierDocument.created_at.desc()).limit(200)))


def offer_gross_price(s: Session, tenant_id: str, product: Product, on: date) -> int:
    """Base price valid at the end of ``on`` (catalog.resolve, P1-1a); 0 if none is approved yet."""
    from datetime import datetime, time, timezone

    from . import catalog

    at = datetime.combine(on, time(23, 59, 59), tzinfo=timezone.utc)
    return catalog.resolve(s, tenant_id, product, None, at)[0] or 0


def offer_net_price(s: Session, tenant_id: str, product: Product, on: date) -> int:
    from .money import vat_from_gross
    from .services import tax_rate_for

    gross = offer_gross_price(s, tenant_id, product, on)
    return gross - vat_from_gross(gross, tax_rate_for(s, product.tax_category, on))


def preview_recipe(s: Session, tenant_id: str, *, product_id: int | None, lines: list[tuple[int, int]],
                   yield_micro: int, on: date) -> dict:
    """Live cost while editing: cost per portion at current average costs,
    food cost % of the NET selling price, and contribution margin."""
    if yield_micro <= 0:
        raise InvalidInventory("yield must be positive")
    wh_costs = {}
    for b in s.scalars(select(StockBalance).where(StockBalance.tenant_id == tenant_id)):
        if b.last_unit_cost_micro:
            wh_costs.setdefault(b.item_id, b.last_unit_cost_micro)  # first warehouse with a cost
    out_lines, total = [], 0
    for item_id, qty in lines:
        it = _item(s, tenant_id, item_id)
        unit = wh_costs.get(item_id, 0)
        cost = muldiv(unit, qty, QTY_SCALE * QTY_SCALE)
        total += cost
        out_lines.append({"item_id": item_id, "name": it.name, "uom": it.uom, "qty_micro": qty,
                          "unit_cost_micro": unit, "cost_cents": cost, "no_cost_yet": unit == 0})
    per_unit = muldiv(total, QTY_SCALE, yield_micro)
    res = {"lines": out_lines, "batch_cost_cents": total, "cost_per_unit_cents": per_unit}
    if product_id is not None:
        p = s.scalar(select(Product).where(Product.id == product_id, Product.tenant_id == tenant_id))
        if p is None:
            raise NotFound("product not found")
        net = offer_net_price(s, tenant_id, p, on)
        res.update({"price_gross_cents": offer_gross_price(s, tenant_id, p, on), "price_net_cents": net,
                    "food_cost_bp": muldiv(per_unit, 10000, net) if net else None,
                    "margin_cents": net - per_unit})
    return res
