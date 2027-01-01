"""Shift and day closing reports: X (interim) and Z (day closure).

X report — one open (or closed) drawer session, any time, writes nothing:
sales by payment method, refunds, cash in / out, expected cash, VAT by rate,
receipt range. The cashier prints it in the middle of a shift.

Z report — one place (location) and one business day, done ONCE in the
office after every drawer of that place is closed. It is numbered per place
(Z1, Z2, ...), its figures are frozen as a canonical JSON snapshot with a
SHA-256 hash, and it is append-only. After a Z no drawer may be opened at
that place for the same business day, so nothing can be sold "after the
closing". Reconciliation rule R15 recomputes every Z from the immutable
sales / refunds / drawers and fails if anything changed afterwards.

Money is integer cents throughout. Payments are simulated (see payments.py).
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import payments, services, sync
from .config import Settings
from .models import (CustomerInvoice, DayClosure, DrawerCashMovement, DrawerSession, Location, Payment, Refund,
                     Register, Sale)

METHODS = ("cash", "card", "transfer")


class DayAlreadyClosed(services.Conflict):
    code = "day_closed"


class DayNotReady(services.Conflict):
    code = "day_not_ready"


def _canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _empty_methods() -> dict[str, int]:
    return {m: 0 for m in METHODS}


def tender_split(s: Session, tenant_id: str, sales: list[Sale]) -> dict[str, dict[str, int]]:
    """Money received per payment method (cash net of change, incl. cash rounding).

    A bill sale (C3) has its tenders in ``payments``; a quick cash sale has
    none and is cash for its cash-due amount.
    """
    ids = [x.id for x in sales]
    tenders: dict[str, list[Payment]] = {}
    if ids:
        for p in s.scalars(select(Payment).where(Payment.tenant_id == tenant_id, Payment.sale_id.in_(ids),
                                                 Payment.status.in_(("captured", "pending")))):
            tenders.setdefault(p.sale_id, []).append(p)
    inv_ids = [p.invoice_id for ps in tenders.values() for p in ps if p.invoice_id]
    invs = ({i.id: i for i in s.scalars(select(CustomerInvoice).where(CustomerInvoice.tenant_id == tenant_id,
                                                                     CustomerInvoice.id.in_(inv_ids)))}
            if inv_ids else {})
    amount, count = _empty_methods(), _empty_methods()
    pending_transfer = 0
    for sale in sales:
        ps = tenders.get(sale.id)
        if ps:
            seen = set()
            for p in ps:
                amount[p.method] += p.amount_cents + (p.rounding_cents if p.method == "cash" else 0)
                if p.method == "transfer" and p.status == "pending":
                    # #48: what is still owed — a credited part will never arrive
                    pending_transfer += payments.invoice_open(invs[p.invoice_id]) if p.invoice_id in invs \
                        else p.amount_cents
                seen.add(p.method)
            for m in seen:
                count[m] += 1
        else:
            m = sale.payment_method if sale.payment_method in METHODS else "cash"
            amount[m] += sale.cash_due_cents if m == "cash" else sale.total_cents
            count[m] += 1
    return {"amount_cents": amount, "sale_count": count, "transfer_pending_cents": pending_transfer}


def _vat(sales: list[Sale], refunds: list[Refund]) -> list[dict]:
    rows: dict[int, dict[str, int]] = {}
    for sale in sales:
        for ln in sale.lines:
            r = rows.setdefault(ln.vat_rate_bp, {"gross_cents": 0, "net_cents": 0, "vat_cents": 0})
            r["gross_cents"] += ln.gross_cents; r["net_cents"] += ln.net_cents; r["vat_cents"] += ln.vat_cents
    for rf in refunds:
        for ln in rf.lines:
            r = rows.setdefault(ln.vat_rate_bp, {"gross_cents": 0, "net_cents": 0, "vat_cents": 0})
            r["gross_cents"] -= ln.gross_cents; r["net_cents"] -= ln.net_cents; r["vat_cents"] -= ln.vat_cents
    return [{"vat_rate_bp": k, **v} for k, v in sorted(rows.items())]


def _figures(s: Session, tenant_id: str, sales: list[Sale], refunds: list[Refund]) -> dict:
    split = tender_split(s, tenant_id, sales)
    refund_by = _empty_methods()
    for rf in refunds:          # #48: a mixed refund counts its card part and its cash part
        refund_by["cash"] += rf.cash_paid_cents
        refund_by["card"] += rf.card_refund_cents
        if rf.payment_method == "transfer":
            refund_by["transfer"] += rf.total_cents
    labels = sorted(x.receipt_label or str(x.receipt_no) for x in sales)
    gross = sum(x.total_cents for x in sales)
    refunded = sum(x.total_cents for x in refunds)
    return {
        "sale_count": len(sales), "gross_cents": gross,
        "vat_cents": sum(x.vat_cents for x in sales) - sum(x.vat_cents for x in refunds),
        "cash_rounding_cents": sum(x.cash_rounding_cents for x in sales),
        "by_method": split["amount_cents"], "count_by_method": split["sale_count"],
        "received_cents": sum(split["amount_cents"].values()),
        "transfer_pending_cents": split["transfer_pending_cents"],
        "refund_count": len(refunds), "refund_cents": refunded, "refund_by_method": refund_by,
        "refunded_paid_cents": sum(refund_by.values()),
        # #48: refunds the cashier made alone within the POS limit (no manager PIN)
        "refund_free_count": sum(1 for x in refunds if x.approver_role == "cashier_limit"),
        "refund_free_cents": sum(x.total_cents for x in refunds if x.approver_role == "cashier_limit"),
        "net_cents": gross - refunded,
        "vat_breakdown": _vat(sales, refunds),
        "first_receipt": labels[0] if labels else None, "last_receipt": labels[-1] if labels else None,
    }


def _expected(d: DrawerSession) -> int:
    if d.status == "closed" and d.expected_cents is not None:
        return d.expected_cents
    return d.opening_float_cents + d.cash_sales_cents - d.cash_refunds_cents + d.cash_in_cents - d.cash_out_cents


def x_report(s: Session, tenant_id: str, drawer_id: int, now: datetime) -> dict:
    d = services.get_drawer(s, tenant_id, drawer_id)
    sales = list(s.scalars(select(Sale).where(Sale.tenant_id == tenant_id, Sale.drawer_session_id == d.id)
                           .order_by(Sale.receipt_no)))
    refunds = list(s.scalars(select(Refund).where(Refund.tenant_id == tenant_id, Refund.drawer_session_id == d.id)
                             .order_by(Refund.refund_no)))
    reg = d.register
    return {
        "kind": "X", "generated_at": now.isoformat(),
        "drawer": {"id": d.id, "status": d.status, "opened_at": d.opened_at.isoformat(), "opened_by": d.opened_by,
                   "closed_at": d.closed_at.isoformat() if d.closed_at else None},
        "register": {"id": reg.id, "code": reg.code, "name": reg.name},
        "location": {"id": reg.location.id, "name": reg.location.name},
        **_figures(s, tenant_id, sales, refunds),
        "cash": {"opening_float_cents": d.opening_float_cents, "cash_in_cents": d.cash_in_cents,
                 "cash_out_cents": d.cash_out_cents, "expected_cents": _expected(d),
                 "counted_cents": d.counted_cents, "variance_cents": d.variance_cents},
    }


# ------------------------------------------------------------------ Z (day)


def _day_documents(s: Session, tenant_id: str, location_id: int, day: date):
    regs = list(s.scalars(select(Register).where(Register.tenant_id == tenant_id, Register.location_id == location_id)
                          .order_by(Register.code)))
    reg_ids = [r.id for r in regs]
    if not reg_ids:
        return regs, [], []
    sales = list(s.scalars(select(Sale).where(Sale.tenant_id == tenant_id, Sale.business_date == day,
                                              Sale.register_id.in_(reg_ids)).order_by(Sale.receipt_no)))
    refunds = list(s.scalars(select(Refund).where(Refund.tenant_id == tenant_id, Refund.business_date == day,
                                                  Refund.register_id.in_(reg_ids)).order_by(Refund.refund_no)))
    return regs, sales, refunds


def _day_drawers(s: Session, tenant_id: str, regs: list[Register], day: date, settings: Settings,
                 sales: list[Sale], refunds: list[Refund]) -> tuple[list[DrawerSession], list[DrawerSession]]:
    """Shifts of the day (opened that day, or holding its documents) and the
    still-open shifts that block the Z (opened on or before that day, or
    holding its documents)."""
    reg_ids = {r.id for r in regs}
    ids = {d.id for d in services.list_drawers_for_day(s, tenant_id, day, settings) if d.register_id in reg_ids}
    ids |= {x.drawer_session_id for x in sales} | {x.drawer_session_id for x in refunds if x.drawer_session_id}
    # a later shift that took in this day's offline sales counts too: its expected cash still moves
    blocking = [d for d in s.scalars(select(DrawerSession).where(
        DrawerSession.tenant_id == tenant_id, DrawerSession.status == "open",
        DrawerSession.register_id.in_(reg_ids)))
        if d.id in ids or services.business_date_for(d.opened_at, settings) <= day] \
        if reg_ids else []
    return _drawers_by_id(s, tenant_id, ids), blocking


def _drawers_by_id(s: Session, tenant_id: str, ids) -> list[DrawerSession]:
    if not ids:
        return []
    return list(s.scalars(select(DrawerSession).where(DrawerSession.tenant_id == tenant_id,
                                                      DrawerSession.id.in_(list(ids)))
                          .order_by(DrawerSession.register_id, DrawerSession.opened_at, DrawerSession.id)))


def _z_body(s: Session, tenant_id: str, location: Location, day: date, regs: list[Register], sales: list[Sale],
            refunds: list[Refund], drawers: list[DrawerSession], cash_days: dict[int, str]) -> dict:
    """``cash_days``: shifts of another business day that hold documents of this one -> that day (F74). They are
    listed, but their cash is in the sums of the Z of that day only: one drawer is counted once."""
    by_drawer_sales: dict[int, int] = {}
    for x in sales:
        by_drawer_sales[x.drawer_session_id] = by_drawer_sales.get(x.drawer_session_id, 0) + 1
    reg_name = {r.id: r.name for r in regs}
    shifts = []
    for d in drawers:
        moves = s.scalar(select(func.count()).select_from(DrawerCashMovement).where(
            DrawerCashMovement.tenant_id == tenant_id, DrawerCashMovement.drawer_session_id == d.id))
        shifts.append({"drawer_id": d.id, "register": reg_name.get(d.register_id, str(d.register_id)),
                       "status": d.status, "opened_by": d.opened_by, "closed_by": d.closed_by,
                       "sale_count": by_drawer_sales.get(d.id, 0),
                       "opening_float_cents": d.opening_float_cents, "cash_in_cents": d.cash_in_cents,
                       "cash_out_cents": d.cash_out_cents, "cash_movements": moves,
                       "expected_cents": _expected(d), "counted_cents": d.counted_cents,
                       "variance_cents": d.variance_cents,
                       **({"cash_day": cash_days[d.id]} if d.id in cash_days else {})})
    counted_here = [x for x in shifts if "cash_day" not in x]
    return {"location": {"id": location.id, "code": location.code, "name": location.name},
            "business_date": day.isoformat(), **_figures(s, tenant_id, sales, refunds),
            "shifts": shifts,
            "counted_cents": sum(x["counted_cents"] or 0 for x in counted_here),
            "expected_cash_cents": sum(x["expected_cents"] for x in counted_here),
            "variance_cents": sum(x["variance_cents"] or 0 for x in counted_here)}


def _live(s: Session, tenant_id: str, location: Location, day: date, settings: Settings) -> tuple[dict, list[str]]:
    regs, sales, refunds = _day_documents(s, tenant_id, location.id, day)
    drawers, blocking = _day_drawers(s, tenant_id, regs, day, settings, sales, refunds)
    reg_name = {r.id: r.name for r in regs}
    blockers = [f"{reg_name.get(d.register_id, d.register_id)}: vahetus #{d.id} on avatud" for d in blocking]
    opened = {d.id: services.business_date_for(d.opened_at, settings) for d in drawers}
    cash_days = {i: x.isoformat() for i, x in opened.items() if x != day}
    return _z_body(s, tenant_id, location, day, regs, sales, refunds, drawers, cash_days), blockers


def _location(s: Session, tenant_id: str, location_id: int) -> Location:
    loc = s.get(Location, location_id)
    if loc is None or loc.tenant_id != tenant_id:
        raise services.NotFound("location not found")
    return loc


def preview(s: Session, tenant_id: str, location_id: int, day: date, settings: Settings, *, now: datetime,
            include_unassigned: bool = False) -> dict:
    loc = _location(s, tenant_id, location_id)
    existing = get_for_day(s, tenant_id, location_id, day)
    body, blockers = _live(s, tenant_id, loc, day, settings)
    # Preview-only: an uncounted shift is unknown, never a counted zero.
    # Do NOT change _z_body or the canonical historical report/hash.
    count_complete = not blockers and all(
        d["counted_cents"] is not None and d["variance_cents"] is not None for d in body["shifts"])
    return {"kind": "Z-preview", **body,
            "counted_cents": body["counted_cents"] if count_complete else None,
            "variance_cents": body["variance_cents"] if count_complete else None,
            "cash_count_complete": count_complete,
            "offline_review": sync.current_money_review_counts(s, tenant_id, location_id,
                                                               include_unassigned=include_unassigned),
            "silent_tills": sync.silent_tills(s, tenant_id, day, now, settings, {location_id}),
            "blockers": blockers, "closure": closure_out(existing) if existing else None}


def get_for_day(s: Session, tenant_id: str, location_id: int, day: date) -> DayClosure | None:
    return s.scalar(select(DayClosure).where(DayClosure.tenant_id == tenant_id, DayClosure.location_id == location_id,
                                             DayClosure.business_date == day))


def lock_place(s: Session, tenant_id: str, location_id: int, *, shared: bool = False) -> None:
    """Until commit, a Z of this place and a late offline document for it take
    turns; late documents do not wait for each other. (SQLite: one writer anyway.)"""
    s.execute(select(Location.id).where(Location.id == location_id, Location.tenant_id == tenant_id)
              .with_for_update(read=shared, key_share=not shared))


def is_closed(s: Session, tenant_id: str, location_id: int, day: date) -> bool:
    return get_for_day(s, tenant_id, location_id, day) is not None


def shift_in_z(s: Session, tenant_id: str, d: DrawerSession) -> bool:
    """Is this shift frozen in a Z of its place? A shift over midnight can be in the Z of
    its first day although its later documents belong to a day still open. The caller
    holds ``lock_place``."""
    return any(d.id in {x["drawer_id"] for x in json.loads(text).get("shifts", [])}
               for text in s.scalars(select(DayClosure.report_json).where(
                   DayClosure.tenant_id == tenant_id, DayClosure.location_id == d.register.location_id,
                   DayClosure.business_date >= d.opened_at.date() - timedelta(days=1))))


def close_day(s: Session, tenant_id: str, location_id: int, day: date, actor: str, now: datetime,
              settings: Settings) -> DayClosure:
    loc = _location(s, tenant_id, location_id)
    if day > services.business_date_for(now, settings):
        raise services.DomainError("a future business day cannot be closed")
    lock_place(s, tenant_id, location_id)
    if is_closed(s, tenant_id, location_id, day):
        raise DayAlreadyClosed("this business day is already closed for this place")
    body, blockers = _live(s, tenant_id, loc, day, settings)
    if blockers:
        raise DayNotReady("close every shift first: " + "; ".join(blockers))
    z_no = (s.scalar(select(func.max(DayClosure.z_no)).where(DayClosure.tenant_id == tenant_id,
                                                             DayClosure.location_id == location_id)) or 0) + 1
    text = _canonical(body)
    c = DayClosure(tenant_id=tenant_id, location_id=location_id, business_date=day, z_no=z_no,
                   created_by=actor, created_at=now, report_json=text,
                   report_hash=hashlib.sha256(text.encode()).hexdigest())
    s.add(c)
    try:
        s.flush()                   # the caller adds its audit row and commits
    except IntegrityError:          # a concurrent close of the same day (or number) lost the race
        s.rollback()
        raise DayAlreadyClosed("this business day was just closed by someone else") from None
    return c


def recompute(s: Session, tenant_id: str, c: DayClosure) -> tuple[str, str]:
    """(stored-text hash, hash of the figures recomputed now) for reconciliation.

    The shifts are the ones frozen in the Z plus any drawer that now holds a
    document of that day, so a late sale or a changed drawer both show."""
    loc = s.get(Location, c.location_id)
    stored = json.loads(c.report_json)
    regs, sales, refunds = _day_documents(s, tenant_id, c.location_id, c.business_date)
    ids = {x["drawer_id"] for x in stored.get("shifts", [])}
    ids |= {x.drawer_session_id for x in sales} | {x.drawer_session_id for x in refunds if x.drawer_session_id}
    # as frozen: a Z made before F74 has no ``cash_day`` and still counts such a shift itself
    cash_days = {x["drawer_id"]: x["cash_day"] for x in stored.get("shifts", []) if "cash_day" in x}
    body = _z_body(s, tenant_id, loc, c.business_date, regs, sales, refunds, _drawers_by_id(s, tenant_id, ids), cash_days)
    # F144: a place or a till may be called something else by now. Only the names are taken as signed (the hash of
    # the stored text guards them); every figure stays the one computed here.
    body["location"]["name"] = stored.get("location", {}).get("name", loc.name)
    signed = {x["drawer_id"]: x["register"] for x in stored.get("shifts", [])}
    for x in body["shifts"]:
        x["register"] = signed.get(x["drawer_id"], x["register"])
    return (hashlib.sha256(c.report_json.encode()).hexdigest(),
            hashlib.sha256(_canonical(body).encode()).hexdigest())


def closure_out(c: DayClosure) -> dict:
    return {"id": c.id, "z_no": c.z_no, "location_id": c.location_id, "business_date": c.business_date.isoformat(),
            "created_by": c.created_by, "created_at": c.created_at.isoformat(), "report_hash": c.report_hash,
            "report": json.loads(c.report_json)}


def list_closures(s: Session, tenant_id: str, location_ids: set[int] | None = None, limit: int = 100) -> list[DayClosure]:
    q = select(DayClosure).where(DayClosure.tenant_id == tenant_id)
    if location_ids is not None:
        q = q.where(DayClosure.location_id.in_(location_ids))
    return list(s.scalars(q.order_by(DayClosure.business_date.desc(), DayClosure.location_id).limit(limit)))
