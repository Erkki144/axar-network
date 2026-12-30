"""Invoice log for the office (#60 P1-6): every till invoice in one read-only register.

An invoice is the immutable ``Sale`` issued when a bill is covered; a refund is a
separate credit note (``Refund``) that references the original invoice and never
edits it. This module answers the office's question - which invoices were issued
in a period (or match a printed number), with their numbers, till, cashier,
payment method, VAT, status and linked credit notes / transfer invoice - and
renders the documents of the period as a CSV for the accountant.

F76: a credit note belongs to the period it was made in, not to that of its
invoice. The CSV has it as a row of its own with negative amounts, so a period
adds up to its Z reports and a later refund does not change an earlier period.

Numbering (ADR-0012 §3, unchanged here): every sale carries the tenant-wide
``receipt_no`` and a gap-free per-register ``register_receipt_no``; when the
register has a prefix the printed label is e.g. ``K1-000123``. A bill paid by
bank transfer also carries a customer invoice number and reference number
(``payments.py``). Nothing in this module writes.
"""

from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, raiseload

from . import services
from .models import CustomerInvoice, Refund, RefundAllocation, Register, Sale, SaleLine

MAX_DAYS = 366
PAGE_DEFAULT = 200
PAGE_MAX = 500
EXPORT_MAX = 10_000
PAYMENT_METHODS = ("cash", "card", "mixed", "transfer")
STATUSES = ("paid", "partially_refunded", "refunded")

PAYMENT_ET = {"cash": "Sularaha", "card": "Kaart", "mixed": "Segamakse", "transfer": "Ülekanne"}
STATUS_ET = {"paid": "Kehtiv", "partially_refunded": "Osaliselt tagastatud",
             "refunded": "Täielikult tagastatud"}

_RECEIPT_NO = re.compile(r"#?(\d{1,9})")


def _filters(tenant_id: str, *, receipt: str | None, date_from: date, date_to: date,
             location_id: int | None, register_id: int | None, payment_method: str | None,
             status: str | None, scope: set[int] | None, doc=Sale):
    """WHERE conditions on Sale (joined to Register), plus the per-sale quantity subqueries.

    ``doc=Refund``: the credit notes of the same filter, by their own day, till and payment
    method; a printed number and the status are those of the invoice."""
    sold_qty = select(func.coalesce(func.sum(SaleLine.quantity), 0)) \
        .where(SaleLine.sale_id == Sale.id).scalar_subquery()
    ref_qty = select(func.coalesce(func.sum(RefundAllocation.refunded_quantity), 0)) \
        .where(RefundAllocation.sale_id == Sale.id).scalar_subquery()
    conds = [Sale.tenant_id == tenant_id]
    text = services.sale_number(receipt or "")
    if text:
        # A printed number finds an invoice on any day (like the till's receipt lookup):
        # digits match the tenant receipt number or a transfer invoice number, text matches
        # the register label or the transfer invoice's reference number.
        m = _RECEIPT_NO.fullmatch(text)
        if m:
            n = int(m.group(1))
            inv_ids = select(CustomerInvoice.sale_id).where(
                CustomerInvoice.tenant_id == tenant_id,
                or_(CustomerInvoice.invoice_no == n, CustomerInvoice.reference_no == text),
                CustomerInvoice.sale_id.is_not(None))
            conds.append(or_(Sale.receipt_no == n, Sale.id.in_(inv_ids)))
        elif 0 < len(text) <= 24:
            inv_ids = select(CustomerInvoice.sale_id).where(
                CustomerInvoice.tenant_id == tenant_id,
                func.upper(CustomerInvoice.reference_no) == text.upper(),
                CustomerInvoice.sale_id.is_not(None))
            conds.append(or_(func.upper(Sale.receipt_label) == text.upper(), Sale.id.in_(inv_ids)))
        else:
            conds.append(Sale.id.is_(None))              # malformed search matches nothing
    else:
        conds.append(doc.business_date >= date_from)
        conds.append(doc.business_date <= date_to)
    if register_id is not None:
        conds.append(Register.id == register_id)
    if location_id is not None:
        conds.append(Register.location_id == location_id)
    if scope is not None:
        conds.append(Register.location_id.in_(scope))
    if payment_method:
        conds.append(doc.payment_method == payment_method)
    if status == "paid":
        conds.append(ref_qty == 0)
    elif status == "partially_refunded":
        conds.append(ref_qty > 0)
        conds.append(ref_qty < sold_qty)
    elif status == "refunded":
        conds.append(sold_qty > 0)
        conds.append(ref_qty >= sold_qty)
    return conds, sold_qty, ref_qty


def _refund_out(r: Refund, names: dict[str, str]) -> dict:
    reg = r.register
    return {"id": r.id, "refund_no": r.refund_no, "refund_label": r.refund_label,
            "created_at": r.created_at.isoformat(),
            "business_date": r.business_date.isoformat(), "total_cents": r.total_cents,
            "vat_cents": r.vat_cents, "net_cents": r.net_cents, "payment_method": r.payment_method,
            "cash_paid_cents": r.cash_paid_cents, "card_refund_cents": r.card_refund_cents,
            "reason": r.reason, "approver_role": r.approver_role,
            "approved_by_name": names.get(r.approved_by, r.approved_by),
            "register": {"id": reg.id, "code": reg.code, "name": reg.name}}


def _credit_notes(tenant_id: str, filters: dict):
    """Narrows a SELECT from Refund to the credit notes of the filter. Found by a printed
    number they are all documents of that invoice, so the place is the invoice's."""
    conds, _, _ = _filters(tenant_id, **filters, doc=Refund)
    at = Sale if services.sale_number(filters["receipt"] or "") else Refund
    return (lambda q: q.join(Sale, Sale.id == Refund.original_sale_id).join(Register, Register.id == at.register_id)
            .where(Refund.tenant_id == tenant_id, *conds))


def _credit_note_out(r: Refund, original, names: dict[str, str]) -> dict:
    sale_id, receipt_no, receipt_label, business_date = original
    loc = r.register.location
    return {**_refund_out(r, names), "location": {"id": loc.id, "code": loc.code, "name": loc.name},
            "cashier_name": names.get(r.cashier_id, r.cashier_id),
            "original": {"sale_id": sale_id, "receipt_no": receipt_no, "receipt_label": receipt_label,
                         "business_date": business_date.isoformat()}}


def _invoice_out(i: CustomerInvoice) -> dict:
    return {"id": i.id, "invoice_no": i.invoice_no, "reference_no": i.reference_no,
            "customer_name": i.customer_name, "status": i.status, "amount_cents": i.amount_cents,
            "paid_cents": i.paid_cents, "credited_cents": i.credited_cents,
            "outstanding_cents": i.amount_cents - i.paid_cents - i.credited_cents,
            "due_date": i.due_date.isoformat(), "created_at": i.created_at.isoformat()}


def invoice_log(s: Session, tenant_id: str, date_from: date, date_to: date, *,
                receipt: str | None = None, location_id: int | None = None, register_id: int | None = None,
                payment_method: str | None = None, status: str | None = None,
                scope: set[int] | None = None, limit: int = PAGE_DEFAULT, offset: int = 0,
                names: dict[str, str] | None = None, export: bool = False) -> dict:
    """Invoices of the period (or the matching printed number) with totals and linked documents."""
    names = names or {}
    filters = dict(receipt=receipt, date_from=date_from, date_to=date_to, location_id=location_id,
                   register_id=register_id, payment_method=payment_method, status=status, scope=scope)
    conds, sold_qty, ref_qty = _filters(tenant_id, **filters)
    credited = _credit_notes(tenant_id, filters)
    # CSV only consumes sales and the overflow flag. Keep the same filtered
    # query and ordering, without materialising receipt lines or JSON totals.
    query = (select(Sale, sold_qty.label("sold_qty"), ref_qty.label("ref_qty"))
             .join(Register, Register.id == Sale.register_id).where(*conds)
             .order_by(Sale.created_at.desc(), Sale.receipt_no.desc()))
    if export:
        limit, offset = EXPORT_MAX, 0
        query = query.options(raiseload(Sale.lines))
    rows = s.execute(query.offset(offset).limit(limit + 1)).all()
    has_more = len(rows) > limit
    if export and has_more:
        return {"has_more": True, "sales": []}
    rows = rows[:limit]
    note_max = EXPORT_MAX if export else PAGE_MAX
    notes = s.execute(credited(select(Refund, Sale.id, Sale.receipt_no, Sale.receipt_label, Sale.business_date)
                               .options(raiseload(Refund.lines), raiseload(Refund.original_sale)))
                      .order_by(Refund.created_at.desc(), Refund.refund_no.desc()).limit(note_max + 1)).all()
    if export and len(notes) > note_max:
        return {"has_more": True, "sales": []}
    credit_notes = [_credit_note_out(r, original, names) for r, *original in notes[:note_max]]
    sale_ids = [sale.id for sale, _, _ in rows]

    refunds_by_sale: dict[str, list[dict]] = {}
    invoices_by_sale: dict[str, list[dict]] = {}
    if sale_ids:
        for r in s.scalars(select(Refund).options(raiseload(Refund.lines), raiseload(Refund.original_sale))
                           .where(Refund.tenant_id == tenant_id,
                                  Refund.original_sale_id.in_(sale_ids))
                           .order_by(Refund.refund_no)):
            refunds_by_sale.setdefault(r.original_sale_id, []).append(_refund_out(r, names))
        for inv in s.scalars(select(CustomerInvoice).where(CustomerInvoice.tenant_id == tenant_id,
                                                           CustomerInvoice.sale_id.in_(sale_ids))
                             .order_by(CustomerInvoice.invoice_no)):
            invoices_by_sale.setdefault(inv.sale_id, []).append(_invoice_out(inv))

    sales = []
    for sale, sold, refunded in rows:
        reg = sale.register
        loc = reg.location
        if sold > 0 and refunded >= sold:
            st = "refunded"
        elif refunded > 0:
            st = "partially_refunded"
        else:
            st = "paid"
        refunds = refunds_by_sale.get(sale.id, [])
        sales.append({
            "id": sale.id, "receipt_no": sale.receipt_no,
            "register_receipt_no": sale.register_receipt_no, "receipt_label": sale.receipt_label,
            "created_at": sale.created_at.isoformat(), "business_date": sale.business_date.isoformat(),
            "register": {"id": reg.id, "code": reg.code, "name": reg.name},
            "location": {"id": loc.id, "code": loc.code, "name": loc.name},
            "cashier_id": sale.cashier_id, "cashier_name": names.get(sale.cashier_id, sale.cashier_id),
            "payment_method": sale.payment_method,
            "net_cents": sale.net_cents, "vat_cents": sale.vat_cents, "total_cents": sale.total_cents,
            "cash_rounding_cents": sale.cash_rounding_cents, "cash_due_cents": sale.cash_due_cents,
            "status": st, "refunded_cents": sum(r["total_cents"] for r in refunds),
            "refunds": refunds, "customer_invoices": invoices_by_sale.get(sale.id, []),
            "lines": [] if export else [
                {"line_no": ln.line_no, "sku": ln.sku, "name": ln.name, "quantity": ln.quantity,
                 "unit_price_cents": ln.unit_price_cents, "gross_cents": ln.gross_cents,
                 "vat_rate_bp": ln.vat_rate_bp, "vat_cents": ln.vat_cents, "net_cents": ln.net_cents}
                for ln in sale.lines
            ],
        })
    if export:
        return {"has_more": False, "sales": sales, "credit_notes": credit_notes}

    total, net, vat, gross = s.execute(
        select(func.count(), func.coalesce(func.sum(Sale.net_cents), 0),
               func.coalesce(func.sum(Sale.vat_cents), 0), func.coalesce(func.sum(Sale.total_cents), 0))
        .select_from(Sale).join(Register, Register.id == Sale.register_id).where(*conds)
    ).one()
    refund_sums = s.execute(credited(select(func.coalesce(func.sum(Refund.total_cents), 0), func.count(Refund.id))
                                     .select_from(Refund))).one()
    return {
        "date_from": None if (receipt or "").strip() else date_from.isoformat(),
        "date_to": None if (receipt or "").strip() else date_to.isoformat(),
        "receipt": (receipt or "").strip() or None,
        "total": total, "offset": offset, "limit": limit, "has_more": has_more,
        "totals": {"count": total, "net_cents": net, "vat_cents": vat, "total_cents": gross,
                   "refunded_cents": refund_sums[0], "refund_count": refund_sums[1]},
        "sales": sales, "credit_notes": credit_notes,
    }


def _euro(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}{cents // 100},{cents % 100:02d}"


def _local_parts(iso: str, zone: ZoneInfo) -> tuple[str, str]:
    at = datetime.fromisoformat(iso)
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    local = at.astimezone(zone)
    return local.strftime("%d.%m.%Y"), local.strftime("%H:%M")


def _csv_text(value: str | None) -> str:
    """Keep operator-entered labels literal when opened in a spreadsheet."""
    text = value or ""
    if text.lstrip(" \t\r\n\v\f\u00a0\ufeff").startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def invoice_log_csv(data: dict, zone: ZoneInfo) -> str:
    """The invoices and credit notes as a semicolon CSV (UTF-8 with BOM) for the accountant, newest first.

    An invoice row names its credit notes but not their sum: that is in the credit notes' own rows."""
    buf = io.StringIO()
    buf.write("\ufeff")
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow(["Arve number", "Üldnumber", "Kuupäev", "Kellaaeg", "Müügikoht", "Kassa", "Kassapidaja",
                "Makseviis", "Neto €", "Käibemaks €", "Kokku €", "Olek", "Algne arve", "Kreeditarved",
                "Ülekandearve", "Viitenumber", "Ülekandearve olek", "Dokument", "Äripäev"])
    documents = [(x, None) for x in data["sales"]] + [(x, x["original"]) for x in data["credit_notes"]]
    for x, original in sorted(documents, key=lambda d: datetime.fromisoformat(d[0]["created_at"]), reverse=True):
        business_day = date.fromisoformat(x["business_date"]).strftime("%d.%m.%Y")
        if original:
            day, clock = _local_parts(x["created_at"], zone)
            w.writerow([
                _csv_text(x["refund_label"]) or str(x["refund_no"]), str(x["refund_no"]), day, clock,
                _csv_text(x["location"]["name"]), _csv_text(x["register"]["name"]), _csv_text(x["cashier_name"]),
                PAYMENT_ET.get(x["payment_method"], x["payment_method"]),
                _euro(-x["net_cents"]), _euro(-x["vat_cents"]), _euro(-x["total_cents"]),
                "", _csv_text(original["receipt_label"]) or str(original["receipt_no"]),
                "", "", "", "", "Kreeditarve", business_day,
            ])
            continue
        day, clock = _local_parts(x["created_at"], zone)
        refunds = x["refunds"]
        invoices = x["customer_invoices"]
        w.writerow([
            _csv_text(x["receipt_label"]) or str(x["receipt_no"]), str(x["receipt_no"]), day, clock,
            _csv_text(x["location"]["name"]), _csv_text(x["register"]["name"]), _csv_text(x["cashier_name"]),
            PAYMENT_ET.get(x["payment_method"], x["payment_method"]),
            _euro(x["net_cents"]), _euro(x["vat_cents"]), _euro(x["total_cents"]),
            STATUS_ET.get(x["status"], x["status"]), "",
            _csv_text(", ".join(r["refund_label"] or str(r["refund_no"]) for r in refunds)),
            _csv_text(", ".join(str(i["invoice_no"]) for i in invoices)),
            _csv_text(", ".join(i["reference_no"] for i in invoices)),
            ", ".join(i["status"] for i in invoices), "Arve", business_day,
        ])
    return buf.getvalue()
