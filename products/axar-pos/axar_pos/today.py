"""The office's first page: how today goes and what waits for a person (owner 27.12).

The same money as the sales report. Today is not over, so it is compared with the same weekday a week
earlier **up to the same time of day**: half a Friday against a whole Friday always looks like a loss.
What waits is only counted here; it is decided in its own view. Read only; a location manager sees
only their own places.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import margin_guard, open_bills, stock_order, sync
from .config import Settings
from .models import DayClosure, DrawerSession, Location, PriceVersion, Product, ProductAvailability, Refund, Register, Sale, TimePrice
from .sales_report import _ZERO, _add, _documents, _finish, change_pct
from .services import business_date_for

CLOSING_DAYS = 14           # how far back a day without its Z is looked for


def _by_place(s: Session, tenant_id: str, day: date, places: set[int] | None, until: datetime | None = None) -> dict:
    out: dict[int, dict] = {}
    for sale, at, _who, place, total, vat, _away in _documents(s, tenant_id, day, day, places):
        if until is None or at <= until:
            _add(out.setdefault(place, dict(_ZERO)), sale, total, vat)
    return {k: _finish(v) for k, v in out.items()}


def _sum(rows: dict) -> dict:
    return {k: sum(r[k] for r in rows.values()) for k in (*_ZERO, "net_cents", "net_vat_cents")}


def _unclosed_days(s: Session, tenant_id: str, today: date, places: set[int] | None) -> list[tuple[date, int]]:
    """(day, place) with sales or refunds in the last weeks, before today, and no day closing (Z)."""
    first, last = today - timedelta(days=CLOSING_DAYS), today - timedelta(days=1)
    busy: set[tuple[date, int]] = set()
    for doc in (Sale, Refund):
        q = (select(doc.business_date, Register.location_id).join(Register, Register.id == doc.register_id)
             .where(doc.tenant_id == tenant_id, doc.business_date >= first, doc.business_date <= last).distinct())
        busy |= {(d, p) for d, p in s.execute(q) if places is None or p in places}
    done = {(d, p) for d, p in s.execute(select(DayClosure.business_date, DayClosure.location_id).where(
        DayClosure.tenant_id == tenant_id, DayClosure.business_date >= first))}
    return sorted(busy - done)


def today(s: Session, tenant_id: str, now: datetime, settings: Settings, places: set[int] | None,
          viewer: str) -> dict:
    tz = ZoneInfo(settings.business_timezone)
    day = business_date_for(now, settings)
    before = day - timedelta(days=7)
    until = now.astimezone(tz) - timedelta(days=7)          # the same time on the clock, also when the clocks changed
    known = {k: n for k, n in s.execute(select(Location.id, Location.name).where(Location.tenant_id == tenant_id))
             if places is None or k in places}

    sold = _by_place(s, tenant_id, day, places)
    earlier = _by_place(s, tenant_id, before, places, until)
    whole = _by_place(s, tenant_id, before, places)
    total, same, full = _sum(sold), _sum(earlier), _sum(whole)

    open_now: dict[int, int] = {}
    old_shifts = []
    for opened_at, place, till in s.execute(
            select(DrawerSession.opened_at, Register.location_id, Register.name)
            .join(Register, Register.id == DrawerSession.register_id)
            .where(DrawerSession.tenant_id == tenant_id, DrawerSession.status == "open")
            .order_by(DrawerSession.opened_at, DrawerSession.id)):
        if place not in known:
            continue
        open_now[place] = open_now.get(place, 0) + 1
        opened = business_date_for(opened_at, settings)
        if opened < day:
            old_shifts.append({"business_date": opened.isoformat(), "place": known[place], "register": till})

    sold_out = [{"product": name, "product_id": pid, "place": known[place], "location_id": place,
                 "since": at.isoformat()} for pid, name, place, at in s.execute(
        select(Product.id, Product.name, ProductAvailability.location_id, ProductAvailability.sold_out_at)
        .join(Product, Product.id == ProductAvailability.product_id)
        .where(ProductAvailability.tenant_id == tenant_id, Product.active.is_(True))
        .order_by(ProductAvailability.sold_out_at, ProductAvailability.id)) if place in known]

    drafts = select(func.count()).select_from(PriceVersion).where(PriceVersion.tenant_id == tenant_id,
                                                                  PriceVersion.status == "draft")
    hours = select(func.count()).select_from(TimePrice).where(TimePrice.tenant_id == tenant_id, TimePrice.status == "draft")
    unpaid = open_bills.out(open_bills.rows(s, tenant_id, now, settings, places))
    nothing = dict(_ZERO, net_cents=0, net_vat_cents=0)
    rows = [{"location_id": k, "name": name, "net_cents": sold.get(k, nothing)["net_cents"],
             "sale_count": sold.get(k, nothing)["sale_count"],
             "same_time_cents": earlier.get(k, nothing)["net_cents"], "open_shifts": open_now.get(k, 0)}
            for k, name in known.items()]
    return {
        "business_date": day.isoformat(), "at": now.isoformat(),
        "totals": total,
        "week_before": {"business_date": before.isoformat(), "same_time_cents": same["net_cents"],
                        "whole_day_cents": full["net_cents"],
                        "change_cents": total["net_cents"] - same["net_cents"],
                        "change_pct": change_pct(total["net_cents"], same["net_cents"])},
        "places": sorted(rows, key=lambda r: (-r["net_cents"], r["name"], r["location_id"])),
        "sold_out": sold_out,
        "open_bills": {k: unpaid[k] for k in ("count", "remaining_cents", "unknown")},
        "waiting": {
            "old_bills": unpaid["old"],
            "old_shifts": old_shifts,
            "unclosed_days": [{"business_date": d.isoformat(), "place": known[p]}
                              for d, p in _unclosed_days(s, tenant_id, day, places)],
            "till_entries": len(sync.quarantine(s, tenant_id, location_ids=places)),
            # Four eyes: one's own price waits for somebody else, so it is told apart.
            "prices": s.scalar(drafts.where(PriceVersion.created_by != viewer)) + s.scalar(hours.where(TimePrice.created_by != viewer)),
            "own_prices": s.scalar(drafts.where(PriceVersion.created_by == viewer)) + s.scalar(hours.where(TimePrice.created_by == viewer)),
            "to_order": len(stock_order.to_order(s, tenant_id, today=day, locations=places)["lines"]),
            # Prices hold in every place, so this waits only for whoever may change them.
            "over_cost": margin_guard.over(s, tenant_id, now=now, day=day) if places is None else [],
        },
    }
