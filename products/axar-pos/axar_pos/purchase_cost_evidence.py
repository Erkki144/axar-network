"""Read-only late invoice cost check against the posted delivery note.

Proves conservation and recorded COGS shares, not external accounting acceptance
or the correctness of every historical lineage decision. Open variances retain
their own status even if positive and negative variances net to zero.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass

from sqlalchemy import select, exists, func, or_
from sqlalchemy.orm import lazyload

from . import inventory
from .models import LateCostShare, PriceVariance, StockMovement, SupplierCreditLine, SupplierDocument, SupplierInvoiceNote, Warehouse


def _document(s, tenant, doc_id):
    return s.scalar(select(SupplierDocument).where(
        SupplierDocument.tenant_id == tenant, SupplierDocument.id == doc_id))


# Bounded IN clauses on both SQLite and PostgreSQL. All source rows are
# loaded per group, not by walking every invoice's dependent tables.
BATCH = 200


def _batches(ids):
    keys = sorted(set(ids))
    for at in range(0, len(keys), BATCH):
        yield keys[at:at+BATCH]


@dataclass
class _Context:
    notes: dict
    linked: dict
    received: dict
    moves: dict
    variances: dict
    shares: dict
    sources: dict
    own_warehouses: set


def _load(s, tenant, invoices):
    notes, linked, received = {}, defaultdict(list), {}
    invoice_ids = [i.id for i in invoices]
    note_ids = {n for i in invoices for n in i.note_ids}
    for batch in _batches(note_ids):
        for note in s.scalars(select(SupplierDocument).where(
                SupplierDocument.tenant_id == tenant, SupplierDocument.id.in_(batch))
                .options(lazyload(SupplierDocument.note_links))):          # a note is never the invoice of other notes
            notes[note.id] = note
        # Include every status/type. A legacy conflicting link must not disappear
        # just because the other document is still draft.
        one = select(SupplierDocument.matches_document_id, SupplierDocument.id).where(
            SupplierDocument.tenant_id == tenant, SupplierDocument.matches_document_id.in_(batch))
        several = select(SupplierInvoiceNote.note_id, SupplierInvoiceNote.invoice_id).where(
            SupplierInvoiceNote.tenant_id == tenant, SupplierInvoiceNote.active.is_(True), SupplierInvoiceNote.note_id.in_(batch))
        for note_id, child in s.execute(one.union_all(several)):
            linked[note_id].append(child)
    review_ids = [i.id for i in notes.values() if i.review]
    for batch in _batches(review_ids):
        received.update(inventory.latest_checks(s, tenant, batch))

    moves, variances, shares, sources = (defaultdict(list) for _ in range(4))
    warehouse_ids, sale_ids = set(), set()
    for batch in _batches([*invoice_ids, *note_ids]):
        for row in s.scalars(select(StockMovement).where(
                StockMovement.tenant_id == tenant, StockMovement.ref_type == "supplier_document",
                StockMovement.ref_id.in_(batch))):
            moves[row.ref_id].append(row)
            warehouse_ids.add(row.warehouse_id)
    for batch in _batches(invoice_ids):
        for row in s.scalars(select(PriceVariance).where(
                PriceVariance.tenant_id == tenant, PriceVariance.credit_id == 0, PriceVariance.document_id.in_(batch))):
            variances[row.document_id].append(row)
            warehouse_ids.add(row.warehouse_id)
        for row in s.scalars(select(LateCostShare).where(
                LateCostShare.tenant_id == tenant, LateCostShare.document_id.in_(batch),
                LateCostShare.credit_id == 0, LateCostShare.refund_id == "")):
            shares[row.document_id].append(row)
            warehouse_ids.add(row.warehouse_id)
            sale_ids.add(row.sale_id)
    for batch in _batches(sale_ids):
        for row in s.scalars(select(StockMovement).where(StockMovement.tenant_id == tenant,
                StockMovement.ref_type == "sale", StockMovement.kind == "sale_consumption",
                StockMovement.ref_id.in_(batch))):
            sources[row.ref_id, row.ref_line].append(row)
    own = set()
    for batch in _batches(warehouse_ids):
        own.update(s.scalars(select(Warehouse.id).where(Warehouse.tenant_id == tenant, Warehouse.id.in_(batch))))
    return _Context(notes, linked, received, moves, variances, shares, sources, own)


def inspect(s, tenant, invoice_id):
    invoice = _document(s, tenant, invoice_id)
    if invoice is None:
        raise inventory.NotFound("document not found")
    if invoice.doc_type != "invoice" or not invoice.matches_document_id:
        return {"status": "not_applicable"}
    if invoice.status != "posted":
        return {"status": "pending"}
    return _evaluate(s, invoice, _load(s, tenant, [invoice]))


def _evaluate(s, invoice, ctx):
    notes = [ctx.notes.get(n) for n in invoice.note_ids]
    if invoice.review or any(note is None or note.doc_type != "delivery_note" or note.status != "posted"
                             or note.supplier_id != invoice.supplier_id for note in notes):
        return {"status": "held", "reason": "source_document"}
    if any(link != invoice.id for note in notes for link in ctx.linked.get(note.id, [])):
        return {"status": "held", "reason": "duplicate_link"}

    billed = inventory.received_lines(s, invoice, checks_by_line={})
    invoice_costs = inventory._line_costs(invoice, billed)
    if invoice.freight_cents and not any(x.net_cents for x in billed):
        return {"status": "held", "reason": "freight"}
    billed_qty, billed_cost, received_qty, received_cost = Counter(), Counter(), Counter(), Counter()
    for line, paper, cost in zip(billed, invoice.lines, invoice_costs, strict=True):
        key = (paper.note_id or invoice.matches_document_id, line.item_id)
        billed_cost[key] += cost
        if line.qty_micro:
            billed_qty[key] += line.qty_micro
    prior = 0
    for note in notes:
        received = inventory.received_lines(s, note, checks_by_line=ctx.received.get(note.id, {}))
        received_costs = inventory._line_costs(note, received)
        prior += sum(received_costs)
        if note.freight_cents and not any(x.net_cents for x in received):
            return {"status": "held", "reason": "freight"}
        for line, cost in zip(received, received_costs):
            received_cost[note.id, line.item_id] += cost
            if line.qty_micro:
                received_qty[note.id, line.item_id] += line.qty_micro
        receipts = [r for r in ctx.moves.get(note.id, []) if r.kind == "receipt"]
        expected = Counter((x.line_no, x.item_id, x.qty_micro, c) for x, c in zip(received, received_costs) if x.qty_micro)
        actual = Counter((r.ref_line, r.item_id, r.qty_micro, r.value_cents) for r in receipts)
        if (actual != expected or any(r.warehouse_id != note.warehouse_id or r.business_date != note.doc_date
                                      or r.cogs_cents or r.negative_stock for r in receipts)):
            return {"status": "held", "reason": "receipt"}
        if receipts and note.warehouse_id not in ctx.own_warehouses:
            return {"status": "held", "reason": "warehouse"}
    if received_qty != billed_qty:
        return {"status": "held", "reason": "quantity"}

    moves = ctx.moves.get(invoice.id, [])
    variances = ctx.variances.get(invoice.id, [])
    shares = ctx.shares.get(invoice.id, [])
    warehouses = {r.warehouse_id for r in moves + variances + shares}
    if not warehouses.issubset(ctx.own_warehouses):
        return {"status": "held", "reason": "warehouse"}
    seqs = [x.ref_line for x in moves] + [x.seq for x in variances]
    if sorted(seqs) != list(range(len(seqs))):
        return {"status": "held", "reason": "posting_sequence"}
    for m in moves:
        if (m.qty_micro or m.negative_stock or m.business_date != invoice.doc_date
                or m.kind not in ("invoice_adjustment", "cogs_adjustment")
                or (m.kind == "invoice_adjustment" and (m.cogs_cents or not m.value_cents))
                or (m.kind == "cogs_adjustment" and (m.value_cents or not m.cogs_cents))):
            return {"status": "held", "reason": "movement"}
    if any(v.business_date != invoice.doc_date or not v.amount_cents or not v.reason for v in variances):
        return {"status": "held", "reason": "variance"}

    # Every COGS adjustment has recorded original sale-line shares. A later
    # refund appends its own share; it cannot change the invoice's original split.
    cogs_by = Counter()
    for m in moves:
        if m.kind == "cogs_adjustment":
            cogs_by[m.item_id, m.warehouse_id] += m.cogs_cents
    shares_by = Counter()
    for share in shares:
        original = ctx.sources.get((share.sale_id, share.sale_ref_line), [])
        if (share.qty_micro <= 0 or share.others_micro < 0 or len(original) != 1
                or (original[0].item_id, original[0].warehouse_id) != (share.item_id, share.warehouse_id)
                or -original[0].qty_micro < share.qty_micro + share.others_micro
                or original[0].cogs_cents != -original[0].value_cents):
            return {"status": "held", "reason": "cogs_shares"}
        shares_by[share.item_id, share.warehouse_id] += share.amount_cents
    if set(cogs_by) != set(shares_by) or cogs_by != shares_by:
        return {"status": "held", "reason": "cogs_shares"}

    current = sum(invoice_costs)
    delta = current - prior
    stock = sum(r.value_cents for r in moves)
    cogs = sum(r.cogs_cents for r in moves)
    unsettled = sum(v.amount_cents for v in variances)
    if delta != stock + cogs + unsettled:
        return {"status": "held", "reason": "sum"}
    # Posting iterates each origin item, and splits its signed difference into
    # same-sign rows. Net equality alone misses equal and opposite lost rows.
    per_item = Counter()
    for sign, costs in ((1, billed_cost), (-1, received_cost)):
        for key, cost in costs.items():
            per_item[key] += sign * cost
    if len(notes) > 1:                 # goods of several notes were followed as posting groups them
        groups = [(item, ids) for item in {i for _, i in per_item} for _, ids, _ in inventory.inflow_groups(
            s, invoice.tenant_id, item, [n for n in notes if (n.id, item) in per_item])]
        per_item = {(item, *ids): sum(per_item[n, item] for n in ids) for item, ids in groups}
    magnitude = sum(abs(r.value_cents) + abs(r.cogs_cents) for r in moves) + sum(abs(v.amount_cents) for v in variances)
    if magnitude != sum(abs(c) for c in per_item.values()):
        return {"status": "held", "reason": "offsetting_rows"}
    # A zero net variance can still contain two opposing unresolved amounts.
    return {"status": "balanced_open" if variances else "balanced",
            "delivery_note_id": invoice.matches_document_id, "delivery_note_no": ", ".join(sorted(n.doc_no for n in notes)),
            "received_cost_cents": prior, "invoiced_cost_cents": current, "difference_cents": delta,
            "stock_cents": stock, "cogs_cents": cogs, "open_cents": unsettled,
            "open_count": len(variances)}


def inspect_all(s, tenant):
    """Batch check posted matched invoices; never sum away individual errors.

    Orphan adjustment/share/variance rows may not refer to an unposted or
    standalone purchase document. The general ledger may otherwise appear
    balanced if both a movement and its balance were altered.
    """
    held, open_rows = [], []
    checked, cursor = 0, None
    while True:
        query = select(SupplierDocument).where(
            SupplierDocument.tenant_id == tenant, SupplierDocument.doc_type == "invoice",
            SupplierDocument.matches_document_id.is_not(None), SupplierDocument.status == "posted")
        if cursor is not None:
            query = query.where(SupplierDocument.id > cursor)
        batch = list(s.scalars(query.order_by(SupplierDocument.id).limit(BATCH)))
        if not batch:
            break
        checked += len(batch)
        cursor = batch[-1].id
        ctx = _load(s, tenant, batch)
        for invoice in batch:
            result = _evaluate(s, invoice, ctx)
            detail = {"purchase_invoice": invoice.id, "doc_no": invoice.doc_no}
            if result["status"] == "held":
                held.append({**detail, "reason": result["reason"]})
            elif result["status"] == "balanced_open":
                open_rows.append({**detail, "reason": "unresolved_purchase_variance",
                                  "open_cents": result["open_cents"], "open_count": result["open_count"]})
    # A legacy non-invoice carrying a matched note is itself contradictory,
    # even if it only received stock and has no explicit adjustment rows.
    for ref, number in s.execute(select(SupplierDocument.id, SupplierDocument.doc_no).where(
            SupplierDocument.tenant_id == tenant, SupplierDocument.status == "posted",
            SupplierDocument.matches_document_id.is_not(None), SupplierDocument.doc_type != "invoice")):
        held.append({"purchase_invoice": ref, "doc_no": number, "reason": "source_document"})

    def valid(ref):
        return exists(select(SupplierDocument.id).where(
            SupplierDocument.tenant_id == tenant, SupplierDocument.id == ref,
            SupplierDocument.doc_type == "invoice", SupplierDocument.matches_document_id.is_not(None),
            SupplierDocument.status == "posted"))
    # Correlated EXISTS avoids giant IN lists; same transaction sees the
    # actual posted document, not a stale set loaded before a concurrent post.
    for ref, kind in s.execute(select(StockMovement.ref_id, StockMovement.kind).where(
            StockMovement.tenant_id == tenant, StockMovement.kind.in_(("invoice_adjustment", "cogs_adjustment")),
            or_(StockMovement.ref_type.not_in(("supplier_document", "supplier_credit")),
                (StockMovement.ref_type == "supplier_document") & ~valid(StockMovement.ref_id))).distinct()):
        held.append({"purchase_invoice": ref, "kind": kind, "reason": "orphan_purchase_adjustment"})
    for model, kind in ((PriceVariance, "variance"), (LateCostShare, "cogs_share")):
        for ref in s.scalars(select(model.document_id).where(
                model.tenant_id == tenant, model.credit_id == 0, ~valid(model.document_id)).distinct()):
            held.append({"purchase_invoice": ref, "kind": kind, "reason": "orphan_purchase_adjustment"})
    return {"checked": checked, "held": held, "open": open_rows}


def inspect_discounts(s, tenant):
    """A supplier's discount moved exactly what it says, invoice by invoice; one taken back moved nothing in the
    end. Its cost of sales is told sale line by sale line, as for an invoice."""
    says, moved, told, per_sale = Counter(), Counter(), Counter(), Counter()
    L = SupplierCreditLine
    for credit, active, cents in s.execute(select(L.credit_id, L.active, func.sum(L.stock_cents)).where(
            L.tenant_id == tenant, L.source.like("discount:%")).group_by(L.credit_id, L.active)):
        says[str(credit)] -= int(cents) if active else 0
    M = StockMovement
    for ref, kind, item, wh, value, cost in s.execute(select(
            M.ref_id, M.kind, M.item_id, M.warehouse_id, func.sum(M.value_cents), func.sum(M.cogs_cents)).where(
            M.tenant_id == tenant, M.ref_type == "supplier_credit").group_by(M.ref_id, M.kind, M.item_id, M.warehouse_id)):
        moved[ref] += int(value) + int(cost)
        if kind == "cogs_adjustment":
            told[ref, item, wh] += int(cost)
    for credit, cents in s.execute(select(PriceVariance.credit_id, func.sum(PriceVariance.amount_cents)).where(
            PriceVariance.tenant_id == tenant, PriceVariance.credit_id != 0).group_by(PriceVariance.credit_id)):
        moved[str(credit)] += int(cents)
    for credit, item, wh, cents in s.execute(select(
            LateCostShare.credit_id, LateCostShare.item_id, LateCostShare.warehouse_id, func.sum(LateCostShare.amount_cents)).where(
            LateCostShare.tenant_id == tenant, LateCostShare.credit_id != 0, LateCostShare.refund_id == "").group_by(
            LateCostShare.credit_id, LateCostShare.item_id, LateCostShare.warehouse_id)):
        per_sale[str(credit), item, wh] += int(cents)
    wrong = {r for r in set(says) | set(moved) if says[r] != moved[r]}
    wrong |= {k[0] for k in set(told) | set(per_sale) if told[k] != per_sale[k]}
    return [{"supplier_credit": int(r), "reason": "supplier_discount"} for r in sorted(wrong)]
