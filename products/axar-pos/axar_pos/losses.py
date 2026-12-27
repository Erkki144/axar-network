"""Losses of a period for the office (button audit G9, 14.12.2026).

Two things are lost money that the till records but nobody could see together:

* returned goods written off (refund line ``disposition = 'waste'``, a reason is
  required, a manager approved the refund) - the refunded amount is paid back
  and the goods do not go back into stock;
* items voided after the kitchen already had them (``order_voids``: reason code,
  who voided, which manager approved) - the kitchen may have made them. A void
  keeps no price (a bill line has none until payment), so voids are counted,
  not valued.

Read only. Business dates follow the till's business day (local time zone and
cut-off hour), so the report matches the day closing. A location manager sees
only their own places.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import services
from .config import Settings
from .models import Location, Order, OrderVoid, Refund, RefundLine, Register

MAX_DAYS = 92


def _utc_window(first: date, last: date, settings: Settings) -> tuple[datetime, datetime]:
    """UTC instants that surely contain every moment of business days first..last (filtered exactly later)."""
    tz = ZoneInfo(settings.business_timezone)
    start = datetime.combine(first, time(0), tz) - timedelta(days=1)
    end = datetime.combine(last + timedelta(days=2), time(0), tz)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def losses(s: Session, tenant_id: str, first: date, last: date, settings: Settings,
           locations: set[int] | None, names: dict[str, str]) -> dict:
    places = {loc.id: loc.name for loc in s.scalars(select(Location).where(Location.tenant_id == tenant_id))}
    regs = {r.id: r for r in s.scalars(select(Register).where(Register.tenant_id == tenant_id))}
    seen = lambda loc_id: locations is None or loc_id in locations      # noqa: E731
    who = lambda staff: names.get(staff, staff) if staff else None      # noqa: E731

    waste = []
    q = (select(RefundLine, Refund).join(Refund, Refund.id == RefundLine.refund_id)
         .where(RefundLine.tenant_id == tenant_id, Refund.tenant_id == tenant_id, RefundLine.disposition == "waste",
                Refund.business_date >= first, Refund.business_date <= last)
         .order_by(Refund.business_date, Refund.refund_no, RefundLine.line_no))
    for ln, rf in s.execute(q):
        reg = regs.get(rf.register_id)
        if reg is None or not seen(reg.location_id):
            continue
        waste.append({"business_date": rf.business_date.isoformat(), "refund_no": rf.refund_no,
                      "refund_label": rf.refund_label,
                      "sale_id": rf.original_sale_id, "sku": ln.sku, "name": ln.name, "quantity": ln.quantity,
                      "gross_cents": ln.gross_cents, "reason": ln.waste_reason or "", "refund_reason": rf.reason,
                      "register": reg.name, "location_id": reg.location_id, "location": places.get(reg.location_id, ""),
                      "cashier": who(rf.cashier_id), "approved_by": who(rf.approved_by)})

    voids = []
    start, end = _utc_window(first, last, settings)
    q = (select(OrderVoid, Order).join(Order, Order.id == OrderVoid.order_id)
         .where(OrderVoid.tenant_id == tenant_id, Order.tenant_id == tenant_id,
                OrderVoid.created_at >= start, OrderVoid.created_at < end)
         .order_by(OrderVoid.created_at))
    for v, o in s.execute(q):
        day = services.business_date_for(v.created_at, settings)
        if not (first <= day <= last) or not seen(o.location_id):
            continue
        voids.append({"business_date": day.isoformat(), "at": v.created_at.isoformat(), "name": v.name,
                      "quantity": v.quantity,
                      "reason_code": v.reason_code, "reason_text": v.reason_text or "",
                      "table": o.table.name if o.table else "", "location_id": o.location_id, "location": places.get(o.location_id, ""),
                      "voided_by": who(v.voided_by), "approved_by": who(v.approved_by)})

    by_product: dict[str, dict] = defaultdict(lambda: {"waste_qty": 0, "waste_cents": 0, "void_qty": 0})
    for w in waste:
        p = by_product[w["name"]]; p["waste_qty"] += w["quantity"]; p["waste_cents"] += w["gross_cents"]
    for v in voids:
        by_product[v["name"]]["void_qty"] += v["quantity"]
    top = sorted(({"name": k, **v} for k, v in by_product.items()),
                 key=lambda x: (-(x["waste_qty"] + x["void_qty"]), -x["waste_cents"], x["name"]))
    by_place = {k: {"location_id": k, "name": n, "waste_qty": 0, "waste_cents": 0, "void_qty": 0}
                for k, n in places.items() if seen(k)}
    for w in waste:
        p = by_place[w["location_id"]]; p["waste_qty"] += w["quantity"]; p["waste_cents"] += w["gross_cents"]
    for v in voids:
        by_place[v["location_id"]]["void_qty"] += v["quantity"]
    return {"from": first.isoformat(), "to": last.isoformat(),
            "by_place": sorted(by_place.values(), key=lambda x: (x["name"].casefold(), x["location_id"])),
            "totals": {"waste_lines": len(waste), "waste_qty": sum(w["quantity"] for w in waste),
                       "waste_cents": sum(w["gross_cents"] for w in waste),
                       "voids": len(voids), "void_qty": sum(v["quantity"] for v in voids)},
            "by_product": top, "waste": waste, "voids": voids}
