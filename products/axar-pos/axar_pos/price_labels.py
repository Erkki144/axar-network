"""Price labels of one place (``Hinnasildid``): what a till there sells on a day, at which price, and what it contains.

Read-only. What is on sale comes from ``catalog.till_catalog`` and the price from ``catalog.current_prices``, so a label never
says another price than the till. A label carries the usual price: a time price holds only between its hours, so it is only
told (``timed``). Allergens come from the recipes; what nobody has checked is never shown as free of allergens.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import allergens, catalog, time_prices
from .catalog import InvalidCatalog
from .models import Location, PriceVersion, Product
from .services import Forbidden, NotFound

NEW_DAYS = 7                  # a price that was another one (or none) a week ago is offered to be printed first
AHEAD_DAYS = 366
CHANGES = 40                  # that many coming moments are looked at; a later one is told when it is nearer


def _prices(s: Session, tenant_id: str, list_id: int | None, at: datetime) -> dict[int, int | None]:
    """What every product costs in a place with this price list at ``at``; None = not sold there."""
    base = catalog.current_prices(s, tenant_id, at)
    return base if list_id is None else {**base, **catalog.current_prices(s, tenant_id, at, list_id)}


def page(s: Session, tenant_id: str, *, location_id: int | None, day: date | None, now: datetime, timezone: str,
         places: frozenset | None) -> dict:
    """``places``: the locations this person may see (None = all). Without ``location_id`` the first of them."""
    rows = [x for x in s.scalars(select(Location).where(Location.tenant_id == tenant_id).order_by(Location.name, Location.id))
            if places is None or x.id in places]
    here = next((x for x in rows if x.id == location_id), None) if location_id is not None else next(iter(rows), None)
    if here is None:
        if location_id is None or s.scalar(select(Location.id).where(Location.tenant_id == tenant_id, Location.id == location_id)) is None:
            raise NotFound("location not found")
        raise Forbidden("labels are printed for the own place only")
    zone = ZoneInfo(timezone)
    today = now.astimezone(zone).date()
    day = day or today
    if not today <= day <= today + timedelta(days=AHEAD_DAYS):
        raise InvalidCatalog("labels are for today or a coming day")
    at = now if day == today else datetime.combine(day, time(), zone)

    prices = _prices(s, tenant_id, here.price_list_id, at)
    before = _prices(s, tenant_id, here.price_list_id, at - timedelta(days=NEW_DAYS))
    later: dict[int, tuple[int | None, datetime]] = {}
    for t in s.scalars(select(PriceVersion.valid_from).where(
            PriceVersion.tenant_id == tenant_id, PriceVersion.status == "approved", PriceVersion.valid_from > at,
            or_(PriceVersion.price_list_id.is_(None), PriceVersion.price_list_id == here.price_list_id))
            .distinct().order_by(PriceVersion.valid_from).limit(CHANGES)):
        then = _prices(s, tenant_id, here.price_list_id, t)
        for pid, cents in prices.items():
            if pid not in later and then.get(pid) != cents:
                later[pid] = (then.get(pid), t)

    eaten = {p["product_id"]: p for p in allergens.overview(s, tenant_id, day)["products"]}
    words = dict(s.execute(select(Product.id, Product.description).where(Product.tenant_id == tenant_id)).all())
    timed = {pid for pid, versions in time_prices.load(s, tenant_id).items()
             if any(v.location_id in (None, here.id) and v.ended_at is None and (v.last_day is None or v.last_day >= day) for v in versions)}
    out = []
    for p in catalog.till_catalog(s, tenant_id, here.id, at):
        # a choice of variants is not sold itself: its variants have labels of their own; an extra lies on no shelf
        if p["open_price"] or p["extra"] or p["variants"] or (cents := prices.get(p["id"])) is None:
            continue
        food, soon = eaten.get(p["id"]), later.get(p["id"])
        out.append({"product_id": p["id"], "sku": p["sku"], "name": p["name"], "description": words.get(p["id"]),
                    "group": p["category"], "group_place": p["category_place"], "price_cents": cents,
                    "changed": before.get(p["id"]) != cents, "was_cents": before.get(p["id"]), "timed": p["id"] in timed,
                    "next": soon and {"price_cents": soon[0], "from": soon[1].isoformat()},
                    "contains": [c["code"] for c in food["contains"]] if food else [],
                    # True only when every part is known: then no word on the label means none of the 14
                    "allergens_known": bool(food and food["linked"] and not food["unchecked"])})
    return {"location_id": here.id, "day": day.isoformat(), "today": today.isoformat(), "new_days": NEW_DAYS,
            "places": [{"id": x.id, "name": x.name} for x in rows], "labels": out}
