"""One calendar month for the accountant: VAT of the sales and of the purchases, the papers behind it, and what is still open.

Read only, for the whole company. These are figures to work from, not a tax return: the accountant decides what goes where.

Sales go by the VAT rate printed on the receipts (``sales_report``). Purchases are the posted supplier invoices dated in
the month, as the paper charged them; goods that did not arrive are settled by the supplier's credit note, on the day of
that note. The VAT of a purchase is worked out from its lines, so a paper may differ by a few cents.

What the program does not know it says. The freight of an invoice has no VAT rate here, and a credit note for goods
bought at two rates cannot be split: both stand apart, with their VAT unknown, and are in no VAT sum."""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import sync
from .config import Settings
from .inventory import muldiv
from .invoice_log import _csv_text, _euro
from .models import (DrawerSession, Location, Register, Supplier, SupplierCredit, SupplierDocument, SupplierInvoiceNote,
                     Warehouse)
from .sales_report import _by_vat
from .services import business_date_for
from .today import unclosed_days

SUMS = ("net_cents", "vat_cents", "blocked_vat_cents", "unknown_vat_net_cents")


def month_days(month: str) -> tuple[date, date]:
    """'2026-02' -> its first and last day; ValueError for anything else."""
    if len(month) != 7:
        raise ValueError("month must be YYYY-MM")
    first = date.fromisoformat(f"{month}-01")
    return first, (first + timedelta(days=31)).replace(day=1) - timedelta(days=1)


def _rate_name(bp: int) -> str:
    return f"{bp / 100:g} %".replace(".", ",")


def _paper(kind: str, no: str, day: date, supplier: Supplier, parts: list[tuple[int | None, bool, int]]) -> dict:
    """``parts``: (rate or None when it is not known, may the VAT be taken back, net). A credit note's nets are negative."""
    rates: dict[int, dict] = {}
    unknown = 0
    for bp, back, net in parts:
        if bp is None:
            unknown += net
            continue
        row = rates.setdefault(bp, {"vat_rate_bp": bp, "name": _rate_name(bp), "net_cents": 0, "vat_cents": 0, "blocked_vat_cents": 0})
        row["net_cents"] += net
        row["vat_cents" if back else "blocked_vat_cents"] += muldiv(net, bp, 10000)
    rows = [rates[k] for k in sorted(rates, reverse=True)]
    known = {k: sum(r[k] for r in rows) for k in ("net_cents", "vat_cents", "blocked_vat_cents")}
    return {"kind": kind, "no": no, "date": day.isoformat(), "supplier": supplier.name, "supplier_code": supplier.code,
            "rates": rows, **known, "unknown_vat_net_cents": unknown,
            "gross_cents": None if unknown else sum(known.values())}


def _invoices(s: Session, tenant_id: str, first: date, last: date) -> list[dict]:
    D = SupplierDocument
    out = []
    for d, supplier in s.execute(select(D, Supplier).join(Supplier, Supplier.id == D.supplier_id).where(
            D.tenant_id == tenant_id, D.doc_type == "invoice", D.status == "posted", D.doc_date >= first, D.doc_date <= last)):
        parts = [(x.vat_rate_bp, x.vat_recoverable, x.net_cents) for x in d.lines]
        if d.freight_cents:
            parts.append((None, True, d.freight_cents))
        out.append(_paper("invoice", d.doc_no, d.doc_date, supplier, parts))
    return out


def _invoice_of(s: Session, tenant_id: str, notes: set[str]) -> dict[str, SupplierDocument]:
    """delivery note -> its posted invoice."""
    D, N = SupplierDocument, SupplierInvoiceNote
    live = (D.tenant_id == tenant_id, D.status == "posted", D.doc_type == "invoice")
    out = {d.matches_document_id: d for d in s.scalars(select(D).where(*live, D.matches_document_id.in_(notes)))}
    out.update({n: d for n, d in s.execute(select(N.note_id, D).join(D, D.id == N.invoice_id).where(
        *live, N.tenant_id == tenant_id, N.active.is_(True), N.note_id.in_(notes)))})
    return out


def _credits(s: Session, tenant_id: str, first: date, last: date) -> list[dict]:
    C, D = SupplierCredit, SupplierDocument
    notes = s.execute(select(C, Supplier).join(Supplier, Supplier.id == C.supplier_id).where(
        C.tenant_id == tenant_id, C.cancelled_at.is_(None), C.credit_date >= first, C.credit_date <= last)).all()
    ids = {x.document_id for c, _ in notes for x in c.lines}
    papers = {d.id: d for d in s.scalars(select(D).where(D.tenant_id == tenant_id, D.id.in_(ids)))} if ids else {}
    billed = _invoice_of(s, tenant_id, ids) if ids else {}
    out = []
    for c, supplier in notes:
        parts = []
        for x in c.lines:
            kind, *rest = x.source.split(":")
            lines = [ln for ln in billed.get(x.document_id, papers[x.document_id]).lines if ln.item_id == x.item_id]
            if kind == "claim":
                lines = [ln for ln in lines if ln.line_no == int(rest[-1])]
            ways = {(ln.vat_rate_bp, ln.vat_recoverable) for ln in lines}
            bp, back = ways.pop() if len(ways) == 1 else (None, True)
            parts.append((bp, back, -x.net_cents))
        out.append(_paper("credit", c.credit_no, c.credit_date, supplier, parts))
    return out


def _open(s: Session, tenant_id: str, first: date, last: date, now: datetime, settings: Settings) -> dict:
    """What may still change the month, or is missing from it."""
    D, N = SupplierDocument, SupplierInvoiceNote
    today = business_date_for(now, settings)
    papers = s.execute(select(D.id, D.doc_type, D.doc_no, D.doc_date, D.status, Supplier.name).join(Supplier, Supplier.id == D.supplier_id)
                       .where(D.tenant_id == tenant_id, D.doc_date <= last, or_(D.status == "draft",
                              (D.status == "posted") & (D.doc_type == "delivery_note")))
                       .order_by(D.doc_date, D.doc_no)).all()
    # an invoice that is only a draft yet is told as the draft, not once more as its note
    has_invoice = set(s.scalars(select(D.matches_document_id).where(D.tenant_id == tenant_id, D.matches_document_id.is_not(None),
                                                                    D.status != "cancelled")))
    has_invoice |= set(s.scalars(select(N.note_id).where(N.tenant_id == tenant_id, N.active.is_(True))))
    one = [{"type": t, "no": no, "date": d.isoformat(), "supplier": name, "status": st}
           for i, t, no, d, st, name in papers if st == "draft" or i not in has_invoice]
    known = {k: n for k, n in s.execute(select(Location.id, Location.name).where(Location.tenant_id == tenant_id))}
    shifts = s.execute(select(DrawerSession.opened_at, Register.name, Register.location_id).join(Register, Register.id == DrawerSession.register_id)
                       .where(DrawerSession.tenant_id == tenant_id, DrawerSession.status == "open").order_by(DrawerSession.opened_at)).all()
    old = [(business_date_for(at, settings), name, place) for at, name, place in shifts]
    return {"month_over": today > last,
            "drafts": [x for x in one if x["status"] == "draft"],
            "notes_without_invoice": [x for x in one if x["status"] == "posted"],
            "shifts": [{"business_date": d.isoformat(), "register": name, "place": known[p]} for d, name, p in old if d <= last and d < today],
            "unclosed_days": [{"business_date": d.isoformat(), "place": known[p]}
                              for d, p in unclosed_days(s, tenant_id, first, min(last, today - timedelta(days=1)), None)],
            "silent_tills": sync.silent_tills(s, tenant_id, last, now, settings),
            "till_entries": len(sync.quarantine(s, tenant_id))}


def month(s: Session, tenant_id: str, first: date, last: date, now: datetime, settings: Settings) -> dict:
    sales = _by_vat(s, tenant_id, first, last, None)
    papers = sorted(_invoices(s, tenant_id, first, last) + _credits(s, tenant_id, first, last),
                    key=lambda x: (x["date"], x["supplier"], x["no"]))
    rates: dict[int, dict] = {}
    for p in papers:
        for r in p["rates"]:
            row = rates.setdefault(r["vat_rate_bp"], {**r, "net_cents": 0, "vat_cents": 0, "blocked_vat_cents": 0})
            for k in ("net_cents", "vat_cents", "blocked_vat_cents"):
                row[k] += r[k]
    bought = {k: sum(p[k] for p in papers) for k in SUMS}
    sold = {"net_cents": sum(r["untaxed_cents"] for r in sales), "vat_cents": sum(r["net_vat_cents"] for r in sales),
            "gross_cents": sum(r["net_cents"] for r in sales)}
    return {"month": first.isoformat()[:7], "from": first.isoformat(), "to": last.isoformat(),
            "sales": {"by_vat": sales, "totals": sold},
            "purchases": {"by_vat": [rates[k] for k in sorted(rates, reverse=True)], "totals": bought, "papers": papers},
            "vat_difference_cents": sold["vat_cents"] - bought["vat_cents"],
            "vat_complete": not any(p["unknown_vat_net_cents"] for p in papers),
            "open": _open(s, tenant_id, first, last, now, settings)}


def purchases_csv(data: dict) -> str:
    """One row per paper and VAT rate; what has no known rate is a row of its own with the VAT left empty."""
    buf = io.StringIO()
    buf.write("\ufeff")
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow(["Liik", "Kuupäev", "Number", "Tarnija kood", "Tarnija", "Määr", "Ilma käibemaksuta €", "Käibemaks €",
                "Mitte tagasi saadav käibemaks €", "Kokku €"])
    for p in data["purchases"]["papers"]:
        head = ["Kreeditarve" if p["kind"] == "credit" else "Arve", p["date"], _csv_text(p["no"]), _csv_text(p["supplier_code"]), _csv_text(p["supplier"])]
        for r in p["rates"]:
            w.writerow([*head, r["name"], _euro(r["net_cents"]), _euro(r["vat_cents"]), _euro(r["blocked_vat_cents"]),
                        _euro(r["net_cents"] + r["vat_cents"] + r["blocked_vat_cents"])])
        if p["unknown_vat_net_cents"]:
            w.writerow([*head, "määr teadmata", _euro(p["unknown_vat_net_cents"]), "", "", ""])
    return buf.getvalue()
