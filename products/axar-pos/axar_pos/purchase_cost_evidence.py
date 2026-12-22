"""Read-only late invoice cost check against the posted delivery note.

Proves conservation and recorded COGS shares, not external accounting acceptance
or the correctness of every historical lineage decision. Open variances retain
their own status even if positive and negative variances net to zero.
"""
from collections import Counter, defaultdict

from sqlalchemy import select

from . import inventory
from .models import LateCostShare, PriceVariance, StockMovement, SupplierDocument, Warehouse


def _document(s, tenant, doc_id):
    return s.scalar(select(SupplierDocument).where(
        SupplierDocument.tenant_id == tenant, SupplierDocument.id == doc_id))


def _moves(s, tenant, doc_id):
    return list(s.scalars(select(StockMovement).where(
        StockMovement.tenant_id == tenant, StockMovement.ref_type == "supplier_document",
        StockMovement.ref_id == doc_id)))


def _cost(s, doc):
    lines = inventory.received_lines(s, doc)
    costs = inventory._line_costs(doc, lines)
    return lines, costs


def inspect(s, tenant, invoice_id):
    invoice = _document(s, tenant, invoice_id)
    if invoice is None:
        raise inventory.NotFound("document not found")
    if invoice.doc_type != "invoice" or not invoice.matches_document_id:
        return {"status": "not_applicable"}
    if invoice.status != "posted":
        return {"status": "pending"}
    note = _document(s, tenant, invoice.matches_document_id)
    if (note is None or note.doc_type != "delivery_note" or note.status != "posted"
            or note.supplier_id != invoice.supplier_id or invoice.review):
        return {"status": "held", "reason": "source_document"}
    other = s.scalar(select(SupplierDocument.id).where(SupplierDocument.tenant_id == tenant,
        SupplierDocument.matches_document_id == note.id, SupplierDocument.id != invoice.id).limit(1))
    if other is not None:
        return {"status": "held", "reason": "duplicate_link"}

    received, received_costs = _cost(s, note)
    billed, invoice_costs = _cost(s, invoice)
    if (note.freight_cents and not any(x.net_cents for x in received)) or (
            invoice.freight_cents and not any(x.net_cents for x in billed)):
        return {"status": "held", "reason": "freight"}
    received_qty, billed_qty = Counter(), Counter()
    for line in received:
        if line.qty_micro:
            received_qty[line.item_id] += line.qty_micro
    for line in billed:
        if line.qty_micro:
            billed_qty[line.item_id] += line.qty_micro
    if received_qty != billed_qty:
        return {"status": "held", "reason": "quantity"}
    receipts = [r for r in _moves(s, tenant, note.id) if r.kind == "receipt"]
    expected = Counter((x.line_no, x.item_id, x.qty_micro, c) for x, c in zip(received, received_costs) if x.qty_micro)
    actual = Counter((r.ref_line, r.item_id, r.qty_micro, r.value_cents) for r in receipts)
    if (actual != expected or any(r.warehouse_id != note.warehouse_id or r.business_date != note.doc_date
                                  or r.cogs_cents or r.negative_stock for r in receipts)):
        return {"status": "held", "reason": "receipt"}

    moves = _moves(s, tenant, invoice.id)
    variances = list(s.scalars(select(PriceVariance).where(
        PriceVariance.tenant_id == tenant, PriceVariance.document_id == invoice.id).order_by(PriceVariance.seq)))
    shares = list(s.scalars(select(LateCostShare).where(
        LateCostShare.tenant_id == tenant, LateCostShare.document_id == invoice.id, LateCostShare.refund_id == "")))
    warehouses = {r.warehouse_id for r in moves + variances + shares}
    own = set(s.scalars(select(Warehouse.id).where(Warehouse.tenant_id == tenant, Warehouse.id.in_(warehouses))))
    if own != warehouses:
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
    source_rows = defaultdict(list)
    if shares:
        for m in s.scalars(select(StockMovement).where(StockMovement.tenant_id == tenant,
                StockMovement.ref_type == "sale", StockMovement.kind == "sale_consumption",
                StockMovement.ref_id.in_({share.sale_id for share in shares}))):
            source_rows[m.ref_id, m.ref_line].append(m)
    for share in shares:
        original = source_rows[share.sale_id, share.sale_ref_line]
        if (share.qty_micro <= 0 or share.others_micro < 0 or len(original) != 1
                or (original[0].item_id, original[0].warehouse_id) != (share.item_id, share.warehouse_id)
                or -original[0].qty_micro < share.qty_micro + share.others_micro
                or original[0].cogs_cents != -original[0].value_cents):
            return {"status": "held", "reason": "cogs_shares"}
        shares_by[share.item_id, share.warehouse_id] += share.amount_cents
    if set(cogs_by) != set(shares_by) or cogs_by != shares_by:
        return {"status": "held", "reason": "cogs_shares"}

    prior, current = sum(received_costs), sum(invoice_costs)
    delta = current - prior
    stock = sum(r.value_cents for r in moves)
    cogs = sum(r.cogs_cents for r in moves)
    unsettled = sum(v.amount_cents for v in variances)
    if delta != stock + cogs + unsettled:
        return {"status": "held", "reason": "sum"}
    # Posting iterates each origin item, and splits its signed difference into
    # same-sign rows. Net equality alone misses equal and opposite lost rows.
    per_item = Counter()
    for line, cost in zip(billed, invoice_costs):
        per_item[line.item_id] += cost
    for line, cost in zip(received, received_costs):
        per_item[line.item_id] -= cost
    magnitude = sum(abs(r.value_cents) + abs(r.cogs_cents) for r in moves) + sum(abs(v.amount_cents) for v in variances)
    if magnitude != sum(abs(c) for c in per_item.values()):
        return {"status": "held", "reason": "offsetting_rows"}
    # A zero net variance can still contain two opposing unresolved amounts.
    return {"status": "balanced_open" if variances else "balanced",
            "delivery_note_id": note.id, "delivery_note_no": note.doc_no,
            "received_cost_cents": prior, "invoiced_cost_cents": current, "difference_cents": delta,
            "stock_cents": stock, "cogs_cents": cogs, "open_cents": unsettled,
            "open_count": len(variances)}
