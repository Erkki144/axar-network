"""The week as one job: many shifts in one press, observed time approved in one press, what the week costs.

Nothing here has rules of its own about work, pay or overlap: every row goes through ``people_admin.save_work`` and
``people_punch_review.save`` exactly as a single one does. A row that is refused does not stop the others; it is
named in the answer, and nothing of it is kept.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Annotated, Callable

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import people_admin as pa, people_costing as calc, people_punch_review as review, services
from .config import Settings
from .models import PeoplePayTerm, PeopleWorkRevision, Refund, Register, Sale

MAX_ROWS = 300
REST_SECONDS = 11 * 3600       # TLS § 51: rest within 24 hours; the law has exceptions, so this only warns
WEEK_SECONDS = 48 * 3600       # TLS § 46: an average over a period; one week above it is a thing to look at


class Batch(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WorkBatchIn(Batch):
    items: Annotated[list[pa.WorkIn], Field(min_length=1, max_length=MAX_ROWS)]


class ClockApproval(review.ReviewIn):
    pass


class ClockBatchIn(Batch):
    items: Annotated[list[ClockApproval], Field(min_length=1, max_length=MAX_ROWS)]


def _each(s: Session, items: list, order: Callable, save: Callable) -> dict:
    """Every row in its own savepoint. Taken by employee, so that two people pressing at once wait and never deadlock."""
    keys = [x.request_key for x in items]
    if len(set(keys)) != len(keys):
        raise services.DomainError("every row needs its own request key")
    saved, refused = [], []
    for index in sorted(range(len(items)), key=lambda i: (*order(items[i]), i)):
        try:
            with s.begin_nested():
                saved.append({"index": index, **save(items[index])})
        except IntegrityError:
            refused.append({"index": index, "reason": "work changed; refresh before saving"})
        except (services.Conflict, services.NotFound, services.DomainError) as exc:
            if exc.status_code >= 500:
                raise
            refused.append({"index": index, "reason": str(exc)})
    return {"saved": sorted(saved, key=lambda r: r["index"]), "refused": sorted(refused, key=lambda r: r["index"])}


def save_many(s: Session, tenant: str, body: WorkBatchIn, actor: str, now: datetime) -> dict:
    return _each(s, body.items, lambda w: (w.staff_id, w.starts_at),
                 lambda w: pa.work_out(pa.save_work(s, tenant, w, actor, now)))


def approve_clock(s: Session, tenant: str, body: ClockBatchIn, actor: str, now: datetime) -> dict:
    """The reviewed draft and its approval in one step: the person has seen plan and clock side by side."""
    from .models import PeoplePunchObservation as Raw
    people = dict(s.execute(select(Raw.id, Raw.staff_id).where(
        Raw.tenant_id == tenant, Raw.id.in_({x.source_id for x in body.items}))).all())

    def one(item: ClockApproval) -> dict:
        if item.action != "attendance_draft":
            raise services.DomainError("only observed working time can be approved here")
        proof = review.save(s, tenant, item, actor, now)
        draft = s.get(PeopleWorkRevision, proof.work_revision_id)
        import json
        from . import people_positions as jobs
        row = pa.save_work(s, tenant, pa.WorkIn(
            request_key="ok-" + proof.id, staff_id=draft.staff_id, location_id=draft.location_id, position=draft.position,
            position_id=jobs.linked_id(s, tenant, work_revision_id=draft.id), kind="attendance", status="approved",
            starts_at=draft.starts_at, ends_at=draft.ends_at, series_id=draft.series_id, expected_revision=draft.revision,
            breaks=[pa.BreakIn.model_validate(b) for b in json.loads(draft.unpaid_breaks_json)],
            correction_note=item.note.strip() or "Observed clock time approved"), actor, now)
        return {"source_id": item.source_id, "series_id": row.series_id, "revision": row.revision, "status": row.status}
    return _each(s, body.items, lambda x: (people.get(x.source_id, ""), x.source_id), one)


def _short_rest(shifts: list, first: datetime, last: datetime) -> list:
    """Shifts after whose start no 24 hours hold 11 hours in a row free."""
    found = []
    for r in shifts:
        if not first <= r.starts_at < last:
            continue
        end = r.starts_at + timedelta(hours=24)
        free, at = 0.0, r.starts_at
        for x in sorted((x for x in shifts if x.ends_at > r.starts_at and x.starts_at < end), key=lambda x: x.starts_at):
            free, at = max(free, (x.starts_at - at).total_seconds()), max(at, x.ends_at)
        if max(free, (end - at).total_seconds()) < REST_SECONDS:
            found.append(r)
    return found


def net_sales(s: Session, tenant: str, first: date, last: date) -> dict[tuple[date, int], int]:
    out: dict[tuple[date, int], int] = {}
    for model, sign in ((Sale, 1), (Refund, -1)):
        for day, place, net in s.execute(select(model.business_date, Register.location_id, func.sum(model.net_cents))
                .join(Register, Register.id == model.register_id)
                .where(model.tenant_id == tenant, model.business_date >= first, model.business_date <= last)
                .group_by(model.business_date, Register.location_id)):
            out[(day, place)] = out.get((day, place), 0) + sign * int(net)
    return out


def summary(s: Session, tenant: str, monday: date, settings: Settings) -> dict:
    """Hours and cost of the planned week (drafts too) by day and place, hours by person, and what to look at."""
    plans = [r for r in pa.latest_work(s, tenant, kind="plan") if r.status != "cancelled"]
    start, end = pa.business_window(monday, settings)[0], pa.business_window(monday + timedelta(days=6), settings)[1]
    near = [r for r in plans if r.starts_at < end + timedelta(days=2) and r.ends_at > start - timedelta(days=2)]
    terms = {t.id: t for t in s.scalars(select(PeoplePayTerm).where(
        PeoplePayTerm.tenant_id == tenant, PeoplePayTerm.id.in_({r.pay_term_id for r in near if r.pay_term_id})))}
    segments = [pa._segment(r, terms.get(r.pay_term_id)) for r in near]
    before = net_sales(s, tenant, monday - timedelta(days=7), monday - timedelta(days=1))
    days = []
    for n in range(7):
        day = monday + timedelta(days=n)
        first, last = pa.business_window(day, settings)
        labour = calc.daily_labour(segments, first, last, last)
        places = {int(k) for k in labour} | {p for d, p in before if d == day - timedelta(days=7)}
        days.append({"day": day.isoformat(), "places": [{
            "location_id": p, "paid_seconds": labour.get(str(p), {}).get("paid_seconds", 0),
            "cost_cents": labour[str(p)]["employer_cost_cents"] if str(p) in labour else 0,
            "sales_before_cents": before.get((day - timedelta(days=7), p))} for p in sorted(places)]})
    people = []
    for staff in sorted({r.staff_id for r in near}):
        mine = [r for r in near if r.staff_id == staff]
        paid = sum(calc.paid_in_window(x, start, end, end) for x in segments if x.staff_id == staff)
        people.append({"staff_id": staff, "paid_seconds": paid, "over_week": paid > WEEK_SECONDS,
                       "short_rest": [r.series_id for r in _short_rest(mine, start, end)]})
    return {"monday": monday.isoformat(), "days": days, "people": people}
