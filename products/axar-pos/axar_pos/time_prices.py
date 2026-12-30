"""Time prices (owner 30.12, docs/AJAHINNAD_K7.md): an approved price of a product that holds on some days between two
times, "soup 4,90 on weekdays 11.00-14.00".

It is a price, not a discount: ``catalog.resolve`` puts it before the usual price of the place, so the till, the bill, a
combo, a refund and the check R14 all get the same answer. A window holds its start and not its end; one past midnight
belongs to the day it starts on. The time zone is written on the price, so a till and the centre read the same clock.
A decided one is never edited: a change is a new one that takes its place, and it is ended, never deleted."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import events
from .models import Location, Product, Staff, TimePrice
from .services import Conflict, DomainError, Forbidden, NotFound

EVERY_DAY = 127                  # bit 0 = Monday
DAY = 24 * 60
AHEAD = 8                        # days looked at for the next change: a week and the night after it
TICK = timedelta(microseconds=1)


class TimePriceRefused(DomainError):
    status_code = 422
    code = "time_price_refused"


# ------------------------------------------------------------------ the clock


def _moment(day: date, minute: int, zone: ZoneInfo, *, last: bool = False) -> datetime:
    """A wall clock time as one moment. The hour that comes twice: the first one starts a window and the second one
    ends it. The hour that does not come: the moment the clock jumps over it."""
    wall = datetime.combine(day + timedelta(days=minute // DAY), time(minute % DAY // 60, minute % 60))
    at = wall.replace(tzinfo=zone, fold=int(last)).astimezone(timezone.utc)
    if at.astimezone(zone).replace(tzinfo=None) != wall:
        at = wall.replace(tzinfo=zone, fold=1).astimezone(timezone.utc)
        while at.astimezone(zone).replace(tzinfo=None) < wall:
            at += timedelta(minutes=1)
    return at


def _to(v) -> int:
    """Minutes from the start of the first day: a window past midnight ends on the next one."""
    return v.to_minute if v.to_minute > v.from_minute else v.to_minute + DAY


def _starts_on(v, day: date) -> bool:
    return bool(v.days >> day.weekday() & 1) and (v.first_day is None or day >= v.first_day) and (v.last_day is None or day <= v.last_day)


def window(v, at: datetime) -> tuple[datetime, datetime] | None:
    """The window of ``v`` that holds ``at``."""
    zone = ZoneInfo(v.timezone)
    today = at.astimezone(zone).date()
    for day in (today, today - timedelta(days=1)):
        if _starts_on(v, day):
            start, end = _moment(day, v.from_minute, zone), _moment(day, _to(v), zone, last=True)
            if start <= at < end:
                return start, end
    return None


def _edges(v, at: datetime) -> list[datetime]:
    zone = ZoneInfo(v.timezone)
    today = at.astimezone(zone).date()
    days = [d for d in (today + timedelta(days=i) for i in range(-1, AHEAD)) if _starts_on(v, d)]
    return [t for d in days for t in (_moment(d, v.from_minute, zone), _moment(d, _to(v), zone, last=True)) if t > at]


def overlap(a, b) -> bool:
    """Do the two ever hold at the same time? The first time they do is within a week of the later start."""
    if (firsts := [v.first_day for v in (a, b) if v.first_day]):
        days = [max(firsts) + timedelta(days=i) for i in range(-1, AHEAD + 1)]
    elif (lasts := [v.last_day for v in (a, b) if v.last_day]):
        days = [min(lasts) - timedelta(days=i) for i in range(-1, AHEAD + 1)]
    else:
        days = [date(2024, 1, 1) + timedelta(days=i) for i in range(AHEAD)]
    for x in days:
        for shift in (-1, 0, 1):
            y = x + timedelta(days=shift)
            if _starts_on(a, x) and _starts_on(b, y) and a.from_minute < _to(b) + shift * DAY and b.from_minute + shift * DAY < _to(a):
                return True
    return False


# ------------------------------------------------------------------ which one holds


def load(s: Session, tenant_id: str, product_ids=None) -> dict[int, list[TimePrice]]:
    """Every one that was ever approved, by product: an ended one still proves the sales of its time."""
    q = select(TimePrice).where(TimePrice.tenant_id == tenant_id, TimePrice.status == "approved")
    if product_ids is not None:
        q = q.where(TimePrice.product_id.in_(product_ids))
    out: dict[int, list[TimePrice]] = {}
    for v in s.scalars(q.order_by(TimePrice.decided_at, TimePrice.id)):
        out.setdefault(v.product_id, []).append(v)
    return out


def _in_use(rows: list[TimePrice], location_id: int | None, at: datetime, before: datetime | None = None) -> list[TimePrice]:
    """What was approved and not ended when somebody sold at ``at``; ``before`` as in ``catalog.resolve``: known to a till
    that has heard of nothing decided since then."""
    known = at + TICK if before is None else min(before, at + TICK)
    return [v for v in rows if v.location_id in (None, location_id) and v.decided_at < known and (v.ended_at is None or v.ended_at >= known)]


def holds(rows: list[TimePrice], location_id: int | None, at: datetime, before: datetime | None = None) -> TimePrice | None:
    """The place's own one before that of every place."""
    now = [v for v in _in_use(rows, location_id, at, before) if window(v, at)]
    return next((v for v in now if v.location_id is not None), now[0] if now else None)


def news(rows: list[TimePrice], at: datetime) -> list[datetime]:
    """The decisions up to ``at`` that a till may not have heard of."""
    return [t for v in rows for t in (v.decided_at, v.ended_at) if t is not None and t <= at]


def at_till(rows: list[TimePrice], location_id: int | None, at: datetime) -> tuple[str | None, int | None]:
    """(what a price that holds now says of its end: "14.00", "24.00" or a date; seconds to the next change of any kind)."""
    mine = _in_use(rows, location_id, at)
    edges = sorted({t for v in mine for t in _edges(v, at)})
    if not edges:
        return None, None
    wait, now, words = -int((at - edges[0]) // timedelta(seconds=1)), holds(rows, location_id, at), None
    if now is not None:
        end = next((t for t in edges if (then := holds(mine, location_id, t)) is None or then.price_cents != now.price_cents), None)
        if end is not None:
            local = end.astimezone(ZoneInfo(now.timezone))
            words = f"{local:%d.%m}" if end - at > timedelta(days=1) else "24.00" if (local.hour, local.minute) == (0, 0) else f"{local:%H.%M}"
    return words, wait


# ------------------------------------------------------------------ OFFICE


def clock(minute: int) -> str:
    return f"{minute // 60:02}.{minute % 60:02}"


def _out(v: TimePrice) -> dict:
    return {"id": v.id, "product_id": v.product_id, "location_id": v.location_id, "price_cents": v.price_cents, "days": v.days,
            "from_minute": v.from_minute, "to_minute": v.to_minute, "first_day": v.first_day and v.first_day.isoformat(),
            "last_day": v.last_day and v.last_day.isoformat(), "status": v.status, "replaces_id": v.replaces_id}


def _over(v: TimePrice, now: datetime) -> bool:
    return v.last_day is not None and now.astimezone(ZoneInfo(v.timezone)).date() > v.last_day + timedelta(days=1)


def listed(s: Session, tenant_id: str, *, now: datetime, viewer: str | None, places: frozenset | None, product_id: int | None = None) -> list[dict]:
    """What is sold by now and what waits for the second person, of one product or of all. ``own``: the viewer proposed
    it and may not approve it; ``yours``: the viewer may change it."""
    from . import catalog

    people = dict(s.execute(select(Staff.id, Staff.display_name).where(Staff.tenant_id == tenant_id)).all())
    names = dict(s.execute(select(Location.id, Location.name).where(Location.tenant_id == tenant_id)).all())
    q = select(TimePrice, Product).join(Product, Product.id == TimePrice.product_id).where(
        TimePrice.tenant_id == tenant_id, TimePrice.ended_at.is_(None), TimePrice.status.in_(("draft", "approved")))
    if product_id is not None:
        q = q.where(TimePrice.product_id == product_id)
    if places is not None:
        q = q.where(or_(TimePrice.location_id.is_(None), TimePrice.location_id.in_(places)))
    rows = [(v, p) for v, p in s.execute(q) if not _over(v, now)]
    return [{**_out(v), "product_name": p.name, "place_name": names.get(v.location_id), "own": v.created_by == viewer,
             "yours": places is None or v.location_id in places, "by": people.get(v.created_by, v.created_by),
             "usual_cents": catalog.usual(s, tenant_id, p, v.location_id, now)[0], "holds_now": v.status == "approved" and window(v, now) is not None}
            for v, p in sorted(rows, key=lambda x: (x[1].name.lower(), x[1].id, x[0].from_minute, x[0].id))]


def for_form(s: Session, tenant_id: str, product_id: int, *, now: datetime, places: frozenset | None) -> dict:
    """The places with what the product usually costs there; ``refused``: why it can have no time price."""
    from . import catalog

    p = _product(s, tenant_id, product_id)
    try:
        _suits(s, tenant_id, p)
        refused = None
    except TimePriceRefused as e:
        refused = str(e)
    return {"usual_cents": catalog.usual(s, tenant_id, p, None, now)[0], "refused": refused, "places": [
        {"id": loc.id, "name": loc.name, "yours": places is None or loc.id in places, "usual_cents": catalog.usual(s, tenant_id, p, loc.id, now)[0]}
        for loc in s.scalars(select(Location).where(Location.tenant_id == tenant_id).order_by(Location.name, Location.id))]}


def _product(s: Session, tenant_id: str, product_id: int) -> Product:
    p = s.scalar(select(Product).where(Product.tenant_id == tenant_id, Product.id == product_id))
    if p is None:
        raise NotFound("product not found")
    return p


def _suits(s: Session, tenant_id: str, p: Product) -> None:
    if not p.active:
        raise TimePriceRefused("the product is not on sale")
    if p.kind == "open_price":
        raise TimePriceRefused("the product has no price of its own")
    if s.scalar(select(Product.id).where(Product.tenant_id == tenant_id, Product.variant_of_id == p.id, Product.active.is_(True)).limit(1)):
        raise TimePriceRefused("choose one of the product's variants")


def _checked(s: Session, tenant_id: str, v: TimePrice, now: datetime, *, drafts: bool) -> None:
    """Why ``v`` can not be sold by: its product, its place, or another one that holds at the same time there."""
    from . import catalog

    p = _product(s, tenant_id, v.product_id)
    _suits(s, tenant_id, p)
    places = list(s.scalars(select(Location.id).where(Location.tenant_id == tenant_id, *([Location.id == v.location_id] if v.location_id else []))))
    if v.location_id and not places:
        raise NotFound("location not found")
    if all(catalog.usual(s, tenant_id, p, i, now)[0] is None for i in places or [None]):
        raise TimePriceRefused("the product is not sold there")
    if v.last_day is not None and (v.last_day < (v.first_day or v.last_day) or _over(v, now)):
        raise TimePriceRefused("the last day is over")
    if not any(_starts_on(v, d) for d in _run(v)):
        raise TimePriceRefused("none of the chosen days is between the dates")
    for other in s.scalars(select(TimePrice).where(
            TimePrice.tenant_id == tenant_id, TimePrice.product_id == v.product_id, TimePrice.id != v.id, TimePrice.ended_at.is_(None),
            TimePrice.location_id.is_(None) if v.location_id is None else TimePrice.location_id == v.location_id,
            TimePrice.status.in_(("draft", "approved") if drafts else ("approved",)))):
        if other.id != v.replaces_id and not _over(other, now) and overlap(v, other):
            raise Conflict(f"overlaps {other.days} {clock(other.from_minute)}-{clock(other.to_minute)} {other.price_cents} {other.status}")


def _run(v: TimePrice) -> list[date]:
    first = v.first_day or (v.last_day - timedelta(days=6) if v.last_day else date(2024, 1, 1))
    return [d for d in (first + timedelta(days=i) for i in range(7)) if v.last_day is None or d <= v.last_day]


def _mine(v: TimePrice | None, places: frozenset | None) -> TimePrice:
    if v is None or (places is not None and v.location_id is not None and v.location_id not in places):
        raise NotFound("time price not found")
    if places is not None and v.location_id is None:
        raise Forbidden("a price of every place is changed by the whole company's manager")
    return v


def _get(s: Session, tenant_id: str, time_price_id: str, places: frozenset | None) -> TimePrice:
    return _mine(s.scalar(select(TimePrice).where(TimePrice.tenant_id == tenant_id, TimePrice.id == time_price_id)
                          .execution_options(populate_existing=True)), places)


def propose(s: Session, tenant_id: str, *, actor: str, now: datetime, zone: str, product_id: int, price_cents: int, days: int,
            from_minute: int, to_minute: int, location_id: int | None = None, first_day: date | None = None, last_day: date | None = None,
            replaces_id: str | None = None, places: frozenset | None = None) -> TimePrice:
    """Nothing changes at a till before a second person approves it. ``replaces_id``: the one it takes the place of; an
    own waiting one is taken back at once, an approved one ends when the new one is approved."""
    from .catalog import _turn

    if places is not None and location_id not in places:
        raise Forbidden("the manager of a place sets the prices of the own place only")
    if from_minute == to_minute or (from_minute, to_minute) == (0, 0):
        raise TimePriceRefused("the window needs a start and another end")
    _turn(s, tenant_id, "time_prices")
    if replaces_id is not None:
        old = _get(s, tenant_id, replaces_id, places)
        if old.product_id != product_id or old.ended_at is not None or old.status not in ("draft", "approved"):
            raise Conflict("the price it would replace has changed meanwhile")
        if old.location_id != location_id:
            raise TimePriceRefused("a time price keeps its place")
        if old.status == "draft":
            if old.created_by != actor:
                raise Conflict("another person's proposal waits for a decision")
            old.status, old.decided_by, old.decided_at = "withdrawn", actor, now
            s.flush()
            replaces_id = old.replaces_id
        elif s.scalar(select(TimePrice.id).where(TimePrice.tenant_id == tenant_id, TimePrice.replaces_id == old.id, TimePrice.status == "draft").limit(1)):
            raise Conflict("another proposal in its place waits for a decision")
    v = TimePrice(id=str(uuid.uuid4()), tenant_id=tenant_id, product_id=product_id, location_id=location_id, price_cents=price_cents,
                  days=days, from_minute=from_minute, to_minute=to_minute, first_day=first_day, last_day=last_day, timezone=zone,
                  replaces_id=replaces_id, status="draft", created_by=actor, created_at=now)
    _checked(s, tenant_id, v, now, drafts=True)
    s.add(v)
    s.flush()
    return v


def decide(s: Session, tenant_id: str, time_price_id: str, *, actor: str, now: datetime, approve: bool, places: frozenset | None = None) -> TimePrice:
    """Four eyes, as with any price. Turning down one's own proposal takes it back."""
    from .catalog import FourEyes, _turn

    _turn(s, tenant_id, "time_prices")
    v = _get(s, tenant_id, time_price_id, places)
    if v.status != "draft":
        raise Conflict("this proposal is already decided")
    own = v.created_by == actor
    if approve:
        if own:
            raise FourEyes("four eyes: the person who proposed a price cannot approve it")
        old = s.get(TimePrice, v.replaces_id, populate_existing=True) if v.replaces_id else None
        _checked(s, tenant_id, v, now, drafts=False)                    # the goods and the other prices may have changed meanwhile
        if old is not None and old.ended_at is None:
            old.ended_at, old.ended_by = now, actor
    v.status = "approved" if approve else "withdrawn" if own else "rejected"
    v.decided_by, v.decided_at = actor, now
    s.flush()
    if approve:
        _changed(s, tenant_id, v, now)
    return v


def end(s: Session, tenant_id: str, time_price_id: str, *, actor: str, now: datetime, places: frozenset | None = None) -> TimePrice:
    """The usual price holds again from now on. Bills keep what is on them."""
    from .catalog import _turn

    _turn(s, tenant_id, "time_prices")
    v = _get(s, tenant_id, time_price_id, places)
    if v.status != "approved":
        raise Conflict("this price is not in use")
    if v.ended_at is None:
        v.ended_at, v.ended_by = now, actor
        s.flush()
        _changed(s, tenant_id, v, now)
    return v


def _changed(s: Session, tenant_id: str, v: TimePrice, now: datetime) -> None:
    events.emit(s, tenant_id=tenant_id, type="pricing.time_price.changed", aggregate_type="time_price", aggregate_id=v.id,
                aggregate_version=1 if v.ended_at is None else 2, now=now,
                payload={"time_price_id": v.id, "product_id": v.product_id, "location_id": v.location_id, "active": v.ended_at is None})


# ------------------------------------------------------- a till with its own database

_FIELDS = ("id", "product_id", "location_id", "price_cents", "days", "from_minute", "to_minute", "timezone", "created_by", "decided_by", "ended_by")
_DAYS, _TIMES = ("first_day", "last_day"), ("created_at", "decided_at", "ended_at")


def for_edge(s: Session, tenant_id: str, location_id: int) -> list[dict]:
    """CENTRAL: the approved ones of this place with those that have ended, so that the till hears of the end."""
    return [{**{f: getattr(v, f) for f in _FIELDS}, **{f: x and x.isoformat() for f in _DAYS + _TIMES for x in (getattr(v, f),)}}
            for v in s.scalars(select(TimePrice).where(
                TimePrice.tenant_id == tenant_id, TimePrice.status == "approved",
                or_(TimePrice.location_id.is_(None), TimePrice.location_id == location_id)).order_by(TimePrice.id))]


def take_from_centre(s: Session, tenant_id: str, goods: dict) -> int:
    """EDGE: a decided one never changes but for its end."""
    if "time_prices" not in goods:                                       # an older centre does not speak of them
        return 0
    n = 0
    for r in goods["time_prices"]:
        ended = r["ended_at"] and datetime.fromisoformat(r["ended_at"])
        v = s.get(TimePrice, r["id"])
        if v is None:
            s.add(TimePrice(tenant_id=tenant_id, status="approved", ended_at=ended, **{f: r[f] for f in _FIELDS},
                            **{f: r[f] and date.fromisoformat(r[f]) for f in _DAYS}, **{f: datetime.fromisoformat(r[f]) for f in _TIMES[:2]}))
            n += 1
        elif v.ended_at != ended:
            v.ended_at, v.ended_by, n = ended, r["ended_by"], n + 1
    s.flush()
    return n
