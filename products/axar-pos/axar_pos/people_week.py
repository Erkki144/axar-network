"""The week as one job: many shifts in one press, observed time approved in one press, what the week costs.

Nothing here has rules of its own about work, pay or overlap: every row goes through ``people_admin.save_work`` and
``people_punch_review.save`` exactly as a single one does, in a transaction of its own. A row that is refused does not
stop the others; it is named in the answer, and nothing of it is kept.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Annotated, Callable

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, case, func, select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, aliased

from . import auth, people_admin as pa, people_costing as calc, people_positions as jobs, people_punch_review as review, services
from .config import Settings
from .models import AuthSession, OutboxEvent, PeoplePayTerm, PeopleWorkRevision, Refund, Sale, Staff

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


OVERLAP = "one person cannot work overlapping locations/jobs"
SWAP = "shifts trade places; cancel one of them, save the other and add the cancelled one again"


def may_go_on(s: Session, who: auth.Principal, now: datetime) -> bool:
    """The right at this moment: a batch takes a while, and the owner's right or session may end meanwhile."""
    if who.demo:
        return True
    alive = s.scalar(select(AuthSession.id).where(AuthSession.id == who.session_id, AuthSession.revoked_at.is_(None),
                                                  AuthSession.expires_at > now))
    staff = s.get(Staff, who.staff_id)
    return alive is not None and staff is not None and staff.active and any(r.role == "owner" for r in staff.roles)


def _deadlock(exc: DBAPIError) -> bool:
    return getattr(exc.orig, "sqlstate", None) == "40P01"


def _alone(s: Session, who: auth.Principal, clock: Callable[[], datetime], work: Callable):
    """One short transaction: its locks are gone before the next row asks for any. The tenant is set again by the
    ``after_begin`` hook (db.request_factory). Returns (result, None) or (None, reason); a refused one leaves nothing."""
    for attempt in range(3):
        s.expunge_all()                          # the next transaction reads what others have done meanwhile
        try:
            if not may_go_on(s, who, clock()):
                s.rollback()
                return None, "your right to do this ended meanwhile"
            done = work()
            s.commit()
            return done, None
        except IntegrityError:                   # somebody made the same job or revision in this very moment: look again
            s.rollback()
            reason = "work changed; refresh before saving"
        except (services.Conflict, services.NotFound, services.DomainError) as exc:
            s.rollback()
            if exc.status_code >= 500:
                raise
            return None, str(exc)
        except DBAPIError as exc:
            s.rollback()
            if not _deadlock(exc) or attempt == 2:
                raise
            reason = "work changed; refresh before saving"
    return None, reason


def _each(s: Session, who: auth.Principal, clock: Callable[[], datetime], items: list, order: Callable, save: Callable,
          together: Callable | None = None) -> dict:
    """Every row in a transaction of its own, so nobody waits for the whole batch: a till sells and a clock is pressed
    between two rows, and two batches never hold what the other one needs. A lost answer is safe: every row has its own
    request key, and a row that is already there answers as before.

    What one row refuses another may make possible (the later shift moves first): refused rows are tried again as long
    as anything goes through."""
    keys = [x.request_key for x in items]
    if len(set(keys)) != len(keys):
        raise services.DomainError("every row needs its own request key")
    s.commit()                                   # what the request itself has read or noted (session last seen)
    saved, refused, left = {}, {}, []
    for i, x in enumerate(items):
        try:
            pa.storable(x)
            left.append(i)
        except services.DomainError as exc:
            refused[i] = str(exc)
    left.sort(key=lambda i: (*order(items[i]), i))
    while left:
        again = []
        for i in left:
            done, reason = _alone(s, who, clock, lambda: save(items[i]))
            if reason is None:
                saved[i] = done
                refused.pop(i, None)
            else:
                refused[i] = reason
                again.append(i)
        # What no single row can do several may do together; that in turn may have made room for a single one.
        if len(again) == len(left) and (together is None or not together(items, saved, refused)):
            break
        left = [i for i in again if i in refused]
    return {"saved": [{"index": i, **saved[i]} for i in sorted(saved)],
            "refused": [{"index": i, "reason": refused[i]} for i in sorted(refused)]}


def save_many(s: Session, who: auth.Principal, body: WorkBatchIn, clock: Callable[[], datetime]) -> dict:
    tenant, now = who.tenant_id, clock()

    def save(w, **more):
        return pa.work_out(pa.save_work(s, tenant, w, who.staff_id, now, **more))

    def trade(items, saved, refused):
        """Planned shifts of one person that take each other's hours: no order of single rows can do it. They go in one
        transaction (it holds only the employee) and everything is checked when all of them stand in their new place.
        Only those that need each other go together, so a shift that cannot move does not spoil a trade beside it."""
        stuck: dict[str, list[int]] = {}
        for i, reason in refused.items():
            if reason == OVERLAP and items[i].series_id:
                stuck.setdefault(items[i].staff_id, []).append(i)
        went = False
        for staff, rows in stuck.items():
            if len(rows) < 2:
                continue
            if any(items[i].kind != "plan" for i in rows):         # actual time also locks places: never several at once
                refused.update(dict.fromkeys(rows, SWAP))
                continue
            for group in _in_each_others_way(s, tenant, staff, {i: items[i] for i in rows}):
                moving = frozenset(items[i].series_id for i in group)

                def all_of_them():
                    done = [save(items[i], moving=moving) for i in group]
                    pa.check_plans(s, tenant, staff)
                    return done
                done, reason = _alone(s, who, clock, all_of_them)
                if reason is None:
                    went = True
                    for i, row in zip(group, done):
                        saved[i] = row
                        del refused[i]
        return went
    return _each(s, who, clock, body.items, lambda w: (w.staff_id, w.starts_at), save, trade)


def _in_each_others_way(s: Session, tenant: str, staff: str, rows: dict) -> list[list[int]]:
    """Groups of rows to be saved together: a row and every other one that still stands (as it is planned or as it is
    published) where this one or one of those goes. Smaller groups first; a row is in one group only."""
    from .people_portal import published
    stands: dict[str, list] = {}
    for r in pa.latest_work(s, tenant, staff_id=staff, kind="plan"):
        stands.setdefault(r.series_id, []).append(r)
    for r, _ in published(s, tenant, staff).values():
        stands.setdefault(r.series_id, []).append(r)
    blocks = {i: {j for j, y in rows.items() if j != i and any(
        (r.ends_at is None or x.starts_at < r.ends_at) and (x.ends_at is None or r.starts_at < x.ends_at) for r in stands.get(y.series_id, []) if r.status != "cancelled")}
        for i, x in rows.items()}
    whole = {}
    for i in rows:
        need, todo = {i}, [i]
        while todo:
            more = blocks[todo.pop()] - need
            need |= more
            todo += more
        whole[i] = need
    groups, taken = [], set()
    for need in sorted(whole.values(), key=lambda g: (len(g), min(g))):
        if len(need) > 1 and not need & taken:
            groups.append(sorted(need))
            taken |= need
    return groups


def approve_clock(s: Session, who: auth.Principal, body: ClockBatchIn, clock: Callable[[], datetime]) -> dict:
    """The reviewed draft and its approval in one transaction: the person has seen plan and clock side by side."""
    tenant, now = who.tenant_id, clock()

    def one(item: ClockApproval) -> dict:
        if item.action != "attendance_draft":
            raise services.DomainError("only observed working time can be approved here")
        proof = review.save(s, tenant, item, who.staff_id, now)
        draft = s.get(PeopleWorkRevision, proof.work_revision_id)
        row = pa.save_work(s, tenant, pa.WorkIn(
            request_key="ok-" + proof.id, staff_id=draft.staff_id, location_id=draft.location_id, position=draft.position,
            position_id=jobs.linked_id(s, tenant, work_revision_id=draft.id), kind="attendance", status="approved",
            starts_at=draft.starts_at, ends_at=draft.ends_at, series_id=draft.series_id, expected_revision=draft.revision,
            breaks=[pa.BreakIn.model_validate(b) for b in json.loads(draft.unpaid_breaks_json)],
            correction_note=item.note.strip() or "Observed clock time approved"), who.staff_id, now)
        return {"source_id": item.source_id, "series_id": row.series_id, "revision": row.revision, "status": row.status}
    return _each(s, who, clock, body.items, lambda x: (x.source_id,), one)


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


def net_sales(s: Session, tenant: str, first: date, last: date) -> dict[tuple[date, int | None], int]:
    """Net sales by day and the place where the sale was made, from the same recorded event as the day's result: a till
    that moves to another place later takes none of it along. Key (day, None): something of that day is not proven."""
    out: dict[tuple[date, int | None], int] = {}
    at, first_sale = aliased(OutboxEvent), aliased(OutboxEvent)
    for model, kind, sign in ((Sale, "pos.sale.completed", 1), (Refund, "pos.refund.completed", -1)):
        proven = and_(at.location_id.is_not(None), model.net_cents == model.total_cents - model.vat_cents)
        q = select(model.business_date, at.location_id, func.sum(model.net_cents)).outerjoin(
            at, and_(at.tenant_id == model.tenant_id, at.type == kind, at.aggregate_id == model.id))
        if model is Refund:
            q = q.outerjoin(first_sale, and_(first_sale.tenant_id == model.tenant_id, first_sale.type == "pos.sale.completed",
                                             first_sale.aggregate_id == model.original_sale_id))
            proven = and_(proven, first_sale.location_id == at.location_id)
        ok = case((proven, 1), else_=0)
        for day, place, net, fine in s.execute(q.add_columns(ok).where(
                model.tenant_id == tenant, model.business_date >= first, model.business_date <= last)
                .group_by(model.business_date, at.location_id, ok)):
            key = (day, place if fine else None)
            out[key] = out.get(key, 0) + sign * int(net)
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
        places = {int(k) for k in labour} | {p for d, p in before if d == day - timedelta(days=7) and p is not None}
        days.append({"day": day.isoformat(), "places": [{
            "location_id": p, "paid_seconds": labour.get(str(p), {}).get("paid_seconds", 0),
            "cost_cents": labour[str(p)]["employer_cost_cents"] if str(p) in labour else 0,
            "sales_before_cents": None if (day - timedelta(days=7), None) in before else before.get((day - timedelta(days=7), p))} for p in sorted(places)]})
    people = []
    for staff in sorted({r.staff_id for r in near}):
        mine = [r for r in near if r.staff_id == staff]
        paid = sum(calc.paid_in_window(x, start, end, end) for x in segments if x.staff_id == staff)
        # Sunday night belongs to the week before, the early Monday after it to the one that is being planned now.
        after = {}
        for r in _short_rest(mine, start - timedelta(days=1), start):
            following = next((x for x in sorted(mine, key=lambda x: x.starts_at) if start <= x.starts_at < r.starts_at + timedelta(hours=24)), None)
            if following is not None:
                after[following.series_id] = {"location_id": r.location_id, "starts_at": r.starts_at.isoformat(), "ends_at": r.ends_at.isoformat()}
        people.append({"staff_id": staff, "paid_seconds": paid, "over_week": paid > WEEK_SECONDS,
                       "short_rest": [r.series_id for r in _short_rest(mine, start, end)], "rest_after": after})
    return {"monday": monday.isoformat(), "days": days, "people": people}
