"""The working time of a shift divided between what it was for, kept version by version (#415 W1).

The calculation is ``work_allocation``. The owner sees it all. Whoever runs a place divides the shifts that were worked there
between the events and the work of that place (owner's decision 31.12): ``scope`` is their places, None is every place. They get
no pay and no cost, and of what went to another place only its length. Nothing here changes a shift, a rate,
a day's result or a payroll; the sums of a period are the same ones that the day's result takes from the working time.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import people_admin as pa, services, work_allocation as wa
from .models import (CateringDraft, CateringDraftRevision, Location, PeoplePayTerm, PeopleWorkShare as Line,
                     PeopleWorkShareRevision as Revision, Staff)

NEAR = timedelta(days=31)                                              # events offered around the period that is looked at


class ShareIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["event", "sales_place", "production", "transport", "administration"]
    draft_id: Annotated[str, Field(min_length=1, max_length=36)] | None = None
    location_id: Annotated[int, Field(strict=True, ge=1, lt=2 ** 31)] | None = None
    activity: Literal["", "preparing", "cooking", "packing", "driving", "serving", "cleaning"] = ""
    seconds: Annotated[int, Field(strict=True, ge=1, le=86400)]


class SharesIn(pa.Input):
    series_id: Annotated[str, Field(min_length=1, max_length=36)]
    work_revision: Annotated[int, Field(strict=True, ge=1)]             # the working time that the person was looking at
    expected_revision: pa.Rev = 0
    shares: list[ShareIn] = Field(max_length=20)                        # none: nothing is said any more, all is unallocated
    note: str = Field(default="", max_length=300)


def _latest(s: Session, tenant: str, series: list[str]) -> dict[str, Revision]:
    rows: dict[str, Revision] = {}
    for r in s.scalars(select(Revision).where(Revision.tenant_id == tenant, Revision.series_id.in_(series))
                       .order_by(Revision.revision.desc())):
        rows.setdefault(r.series_id, r)
    return rows


def _lines(s: Session, tenant: str, revisions: list[str]) -> dict[str, list[Line]]:
    rows: dict[str, list[Line]] = {}
    for x in s.scalars(select(Line).where(Line.tenant_id == tenant, Line.revision_id.in_(revisions)).order_by(Line.position)):
        rows.setdefault(x.revision_id, []).append(x)
    return rows


def _share(x: ShareIn | Line) -> wa.Share:
    return wa.Share(wa.Carrier(x.kind, x.draft_id or str(x.location_id)), x.seconds, x.activity)


def _plain(x: Line) -> dict:
    return {"kind": x.kind, "draft_id": x.draft_id, "location_id": x.location_id, "activity": x.activity, "seconds": x.seconds}


def out(s: Session, r: Revision) -> dict:
    return {"series_id": r.series_id, "revision": r.revision, "note": r.note, "created_at": r.created_at.isoformat(),
            "shares": [_plain(x) for x in _lines(s, r.tenant_id, [r.id]).get(r.id, [])]}


def _event_places(s: Session, tenant: str, drafts: set[str]) -> dict[str, int]:
    return dict(s.execute(select(CateringDraft.id, CateringDraft.location_id)
                          .where(CateringDraft.tenant_id == tenant, CateringDraft.id.in_(drafts))).all())


def _outside(x: Line, scope: set[int] | None, event_places: dict[str, int]) -> bool:
    return scope is not None and (event_places.get(x.draft_id) if x.draft_id else x.location_id) not in scope


def _reachable(s: Session, tenant: str, series: str, scope: set[int] | None):
    """The shift as it stands now. One worked at another place is not there for whoever runs this one."""
    work = next((r for r in pa.latest_work(s, tenant, kind="attendance") if r.series_id == series), None)
    if work is None or (scope is not None and work.location_id not in scope):
        raise services.NotFound("work series not found")
    return work


def save(s: Session, tenant: str, body: SharesIn, actor: str, now: datetime, scope: set[int] | None = None) -> Revision:
    pa.storable(body)
    work = _reachable(s, tenant, body.series_id, scope)
    old = pa._replay(s, tenant, Revision, body)
    if old is not None:
        return old
    pa._staff(s, tenant, work.staff_id, active=False, lock="work")      # a correction of the same person's time waits, and we for it
    old = pa._replay(s, tenant, Revision, body)
    if old is not None:
        return old
    s.expire_all()
    work = _reachable(s, tenant, body.series_id, scope)                 # a correction may have moved it to another place meanwhile
    prev = _latest(s, tenant, [body.series_id]).get(body.series_id)
    if work.revision != body.work_revision or body.expected_revision != (prev.revision if prev else 0):
        raise services.Conflict("work changed; refresh before saving")
    if work.status == "cancelled":
        raise services.Conflict("cancelled work is not divided")
    if prev and scope is not None:
        lines = _lines(s, tenant, [prev.id]).get(prev.id, [])
        there = _event_places(s, tenant, {x.draft_id for x in lines if x.draft_id})
        if any(_outside(x, scope, there) for x in lines):
            raise services.Forbidden("a part of this shift is for another place")
    for x in body.shares:
        if (x.kind == "event") != (x.draft_id is not None) or (x.kind == "event") == (x.location_id is not None):
            pa._bad("an event is named by the event and other work by the place")
        if x.location_id is not None:
            if scope is not None and x.location_id not in scope:
                raise services.NotFound("location not found")
            pa._location(s, tenant, x.location_id)
        else:
            place = _event_places(s, tenant, {x.draft_id}).get(x.draft_id)
            if place is None or (scope is not None and place not in scope):
                raise services.NotFound("event not found")
    try:
        wa.check_shares(pa._segment(work, None), [_share(x) for x in body.shares])
    except ValueError as exc:
        pa._bad(str(exc))
    row = Revision(id=pa._uuid(), tenant_id=tenant, series_id=body.series_id, revision=prev.revision + 1 if prev else 1,
                   staff_id=work.staff_id, work_revision_id=work.id, note=body.note.strip(), request_key=body.request_key,
                   request_hash=pa._hash(body), created_by=actor, created_at=now)
    s.add(row)
    s.flush()
    s.add_all(Line(id=pa._uuid(), tenant_id=tenant, revision_id=row.id, position=n, kind=x.kind, draft_id=x.draft_id,
                   location_id=x.location_id, activity=x.activity, seconds=x.seconds) for n, x in enumerate(body.shares))
    s.flush()
    pa.told(s, tenant, work.location_id, "attendance", body.series_id, work.revision, now)
    return row


def _events(s: Session, tenant: str, first: date, last: date, named: set[str], scope: set[int] | None = None) -> list[dict]:
    """The events of these days and every one that is already named; their title and day as they stand now."""
    newest = (select(CateringDraftRevision.draft_id, func.max(CateringDraftRevision.revision).label("n"))
              .where(CateringDraftRevision.tenant_id == tenant).group_by(CateringDraftRevision.draft_id).subquery())
    rows = s.execute(select(CateringDraftRevision.draft_id, CateringDraftRevision.title, CateringDraftRevision.event_date)
                     .join(newest, (newest.c.draft_id == CateringDraftRevision.draft_id) & (newest.c.n == CateringDraftRevision.revision))
                     .join(CateringDraft, (CateringDraft.id == CateringDraftRevision.draft_id) & (CateringDraft.tenant_id == tenant))
                     .where(CateringDraftRevision.tenant_id == tenant, *([] if scope is None else [CateringDraft.location_id.in_(scope)]))
                     .order_by(CateringDraftRevision.event_date, CateringDraftRevision.title))
    return [{"draft_id": i, "title": t, "event_date": d.isoformat()} for i, t, d in rows
            if first - NEAR <= d <= last + NEAR or i in named]


SUMS = ("paid_seconds", "known_gross_cents", "known_employer_cost_cents", "missing_rate_segments", "missing_burden_segments",
        "estimated_segments")


def _totals(segments: list, shares: dict, days: list[date], now: datetime, settings) -> tuple[dict, set[str]]:
    """The sums by carrier, day by day as the day's result counts them, and the shifts that have to be looked at again."""
    totals: dict[wa.Carrier | None, dict] = {}
    again: set[str] = set()
    for day in days:
        a, b = pa.business_window(day, settings)
        for (_place, carrier), row in wa.labour_by_carrier(segments, shares, a, b, now.replace(microsecond=0)).items():
            into = totals.setdefault(carrier, dict.fromkeys(SUMS, 0))
            for name in SUMS:
                into[name] += row[name]
            again.update(row["to_review"])
    return totals, again


def of_event(s: Session, tenant: str, draft_id: str, now: datetime, settings) -> dict:
    """What the approved working time gave to one event, over all its days: the same sums as in ``report``."""
    named = select(Line.revision_id).where(Line.tenant_id == tenant, Line.draft_id == draft_id)
    series = set(s.scalars(select(Revision.series_id).where(Revision.tenant_id == tenant, Revision.id.in_(named))))
    work = {r.series_id: r for r in pa.latest_work(s, tenant, kind="attendance") if r.status != "cancelled"}
    said = _latest(s, tenant, list(series & set(work)))
    lines = _lines(s, tenant, [r.id for r in said.values()])
    mine = {k: [x for x in lines.get(r.id, []) if x.draft_id == draft_id] for k, r in said.items()}
    mine = {k: xs for k, xs in mine.items() if xs}
    days = set()
    for k in mine:
        day, last = (services.business_date_for(t, settings) for t in (work[k].starts_at, work[k].ends_at or work[k].starts_at))
        while day <= last:
            days.add(day)
            day += timedelta(days=1)
    days = sorted(days)
    out = {"totals": dict.fromkeys(SUMS, 0), "crew": [], "stages": {}, "to_review": []}
    if not mine:
        return out
    # A person's cents are rounded over their whole day, so the rest of these people's work of these days is needed as well.
    staff = {work[k].staff_id for k in mine}
    start, end = pa.business_window(days[0], settings)[0], pa.business_window(days[-1], settings)[1]
    near = [r for r in work.values() if r.staff_id in staff and r.starts_at < end and (r.ends_at is None or r.ends_at > start)]
    terms = {t.id: t for t in s.scalars(select(PeoplePayTerm).where(PeoplePayTerm.tenant_id == tenant,
                                        PeoplePayTerm.id.in_({r.pay_term_id for r in near if r.pay_term_id})))}
    told = _latest(s, tenant, [r.series_id for r in near])
    all_lines = _lines(s, tenant, [r.id for r in told.values()])
    shares = {k: [_share(x) for x in all_lines.get(r.id, [])] for k, r in told.items()}
    totals, again = _totals([pa._segment(r, terms.get(r.pay_term_id)) for r in near], shares, days, now, settings)
    out["totals"] = totals.get(wa.Carrier("event", draft_id), out["totals"])
    people = dict(s.execute(select(Staff.id, Staff.display_name).where(Staff.tenant_id == tenant, Staff.id.in_(staff))).all())
    crew: dict[str, int] = {}
    for k, xs in mine.items():
        if k in again:                                                  # the shift was corrected after it was divided
            out["to_review"].append({"staff": people.get(work[k].staff_id), "business_date":
                                     services.business_date_for(work[k].starts_at, settings).isoformat()})
        else:
            crew[work[k].staff_id] = crew.get(work[k].staff_id, 0) + sum(x.seconds for x in xs)
            for x in xs:
                out["stages"][x.activity] = out["stages"].get(x.activity, 0) + x.seconds
    out["crew"] = sorted(({"staff": people.get(k), "seconds": n} for k, n in crew.items()), key=lambda x: (-x["seconds"], x["staff"] or ""))
    return out


def _days(s: Session, tenant: str, first: date, days: int, settings) -> tuple[date, list]:
    last = first + timedelta(days=days - 1)
    start, end = pa.business_window(first, settings)[0], pa.business_window(last, settings)[1]
    work = [r for r in pa.latest_work(s, tenant, kind="attendance")
            if r.status != "cancelled" and r.starts_at < end and (r.ends_at is None or r.ends_at > start)]
    return last, work


def _shift(r, segment, staff: str | None, place: str | None, mine: Revision | None, shares: list[dict], divided: int, again: set[str]) -> dict:
    paid = wa.paid_seconds(segment) if r.ends_at else None
    return {"series_id": r.series_id, "work_revision": r.revision, "staff": staff, "location_id": r.location_id,
            "place": place, "position": r.position, "starts_at": r.starts_at.isoformat(),
            "ends_at": r.ends_at.isoformat() if r.ends_at else None, "status": r.status, "paid_seconds": paid,
            "share_revision": mine.revision if mine else 0, "shares": shares,
            "left_seconds": None if paid is None else max(0, paid - divided), "to_review": r.series_id in again}


def hours(s: Session, tenant: str, first: date, days: int, now: datetime, settings, scope: set[int] | None) -> dict:
    """The shifts of these places and what they were for, in hours. Pay is not even read. A part that went elsewhere is a
    length without a name, and such a shift is changed by the owner alone."""
    last, work = _days(s, tenant, first, days, settings)
    work = [r for r in work if scope is None or r.location_id in scope]
    segments = [pa._segment(r, None) for r in work]
    said = _latest(s, tenant, [r.series_id for r in work])
    lines = _lines(s, tenant, [r.id for r in said.values()])
    shares = {series: [_share(x) for x in lines.get(r.id, [])] for series, r in said.items()}
    _sums, again = _totals(segments, shares, [first + timedelta(days=n) for n in range(days)], now, settings)
    named = {x.draft_id for xs in lines.values() for x in xs if x.draft_id}
    there = _event_places(s, tenant, named)
    people = dict(s.execute(select(Staff.id, Staff.display_name).where(Staff.tenant_id == tenant,
                                                                       Staff.id.in_({r.staff_id for r in work}))).all())
    places = {i: n for i, n in s.execute(select(Location.id, Location.name).where(Location.tenant_id == tenant)) if scope is None or i in scope}
    shifts = []
    for r, segment in sorted(zip(work, segments), key=lambda x: (x[0].starts_at, x[0].series_id)):
        mine = said.get(r.series_id)
        xs = lines.get(mine.id, []) if mine else []
        away = [_outside(x, scope, there) for x in xs]
        seen = [{"kind": "elsewhere", "seconds": x.seconds} if out_ else _plain(x) for x, out_ in zip(xs, away)]
        shifts.append({**_shift(r, segment, people.get(r.staff_id), places.get(r.location_id), mine, seen,
                                sum(x.seconds for x in xs), again), "locked": any(away)})
    return {"date_from": first.isoformat(), "date_to": last.isoformat(), "shifts": shifts,
            "events": _events(s, tenant, first, last, named, scope),
            "places": [{"location_id": i, "name": n} for i, n in sorted(places.items(), key=lambda x: x[1])]}


def report(s: Session, tenant: str, first: date, days: int, now: datetime, settings) -> dict:
    last, work = _days(s, tenant, first, days, settings)
    terms = {t.id: t for t in s.scalars(select(PeoplePayTerm).where(PeoplePayTerm.tenant_id == tenant,
                                        PeoplePayTerm.id.in_({r.pay_term_id for r in work if r.pay_term_id})))}
    segments = [pa._segment(r, terms.get(r.pay_term_id)) for r in work]
    said = _latest(s, tenant, [r.series_id for r in work])
    lines = _lines(s, tenant, [r.id for r in said.values()])
    shares = {series: [_share(x) for x in lines.get(r.id, [])] for series, r in said.items()}
    totals, again = _totals(segments, shares, [first + timedelta(days=n) for n in range(days)], now, settings)
    people = dict(s.execute(select(Staff.id, Staff.display_name).where(Staff.tenant_id == tenant)).all())
    places = dict(s.execute(select(Location.id, Location.name).where(Location.tenant_id == tenant)).all())
    named = {x.draft_id for xs in lines.values() for x in xs if x.draft_id}
    events = _events(s, tenant, first, last, named)
    titles = {e["draft_id"]: e["title"] for e in events}

    def carrier_out(carrier, row):
        missing = row["missing_rate_segments"] or row["missing_burden_segments"]
        event = carrier is not None and carrier.kind == "event"
        return {"kind": carrier.kind if carrier else "unallocated", "draft_id": carrier.ref if event else None,
                "location_id": int(carrier.ref) if carrier and not event else None,
                "name": (titles.get(carrier.ref) if event else places.get(int(carrier.ref))) if carrier else None,
                "paid_seconds": row["paid_seconds"], "known_employer_cost_cents": row["known_employer_cost_cents"],
                "gross_cents": None if row["missing_rate_segments"] else row["known_gross_cents"],
                "employer_cost_cents": None if missing else row["known_employer_cost_cents"],
                "status": "missing" if missing else "estimate" if row["estimated_segments"] else "confirmed_input"}

    def shift_out(r, segment):
        mine = said.get(r.series_id)
        return _shift(r, segment, people.get(r.staff_id), places.get(r.location_id), mine,
                      [_plain(x) for x in lines.get(mine.id, [])] if mine else [], sum(x.seconds for x in shares.get(r.series_id, [])), again)

    order = sorted(totals, key=lambda c: (c is None, c.kind != "event" if c else False, c.kind if c else "", c.ref if c else ""))
    return {"date_from": first.isoformat(), "date_to": last.isoformat(), "carriers": [carrier_out(c, totals[c]) for c in order],
            "shifts": [shift_out(r, g) for r, g in sorted(zip(work, segments), key=lambda x: (x[0].starts_at, x[0].series_id))],
            "events": events, "places": [{"location_id": i, "name": n} for i, n in sorted(places.items(), key=lambda x: x[1])]}
