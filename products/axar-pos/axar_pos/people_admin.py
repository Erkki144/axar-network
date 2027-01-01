"""Owner-scoped PEOPLE planning/attendance and management cost evidence.

Append-only versions protect history. Payroll/legal posting is out of scope.
All work records use Staff IDs, never a second employee registry.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date, datetime, time, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import events, people_costing as calc, services
from .models import Location, Staff, PeoplePayTerm, PeopleWorkRevision, PeopleDayCostRevision, PeopleRecurringCost, PeopleResultClose
from .config import Settings

Cents = Annotated[int, Field(strict=True, ge=0, le=100_000_000)]
Key = Annotated[str, Field(min_length=8, max_length=64)]
Position = Annotated[str, Field(min_length=1, max_length=100)]
Rev = Annotated[int, Field(strict=True, ge=0)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_key: Key


class TermIn(Input):
    staff_id: str
    location_id: int | None = None
    position: Position = "*"
    position_id: str | None = None
    create_position: bool = False
    effective_at: AwareDatetime
    kind: Literal["hourly", "monthly"]
    gross_cents: Cents
    employer_cost_bp: Annotated[int, Field(strict=True, ge=10000, le=100000)] | None = None
    monthly_paid_minutes: Annotated[int, Field(strict=True, ge=1, le=100000)] | None = None


class BreakIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start: AwareDatetime
    end: AwareDatetime | None = None
    paid: bool = False


class WorkIn(Input):
    staff_id: str
    location_id: int
    position: Position
    position_id: str | None = None
    create_position: bool = False
    kind: Literal["plan", "attendance"]
    status: Literal["draft", "approved", "cancelled"] = "draft"
    starts_at: AwareDatetime
    ends_at: AwareDatetime | None = None
    breaks: list[BreakIn] = Field(default_factory=list, max_length=20)
    series_id: str | None = None
    expected_revision: Rev = 0
    correction_note: str = Field(default="", max_length=300)


class DayCostIn(Input):
    location_id: int
    business_date: date
    category: Literal["rent", "other"]
    amount_cents: Annotated[int, Field(strict=True, ge=-100_000_000, le=100_000_000)]
    status: Literal["estimated", "confirmed"]
    note: str = Field(default="", max_length=300)
    expected_revision: Rev = 0



class RecurringCostIn(Input):
    location_id: int
    category: Literal["rent", "other"]
    effective_from: date
    monthly_cents: Cents
    active: bool = True
    note: str = Field(default="", max_length=300)


class ResultCloseIn(Input):
    location_id: int
    business_date: date
    expected_revision: Rev = 0
    expected_evidence_hash: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    allow_provisional: bool = False
    confirm_attendance_complete: bool = False
    confirm_expenses_complete: bool = False
    reason: str = Field(default="", max_length=300)


def _bad(message: str):
    raise services.DomainError(message)


def storable(body: BaseModel) -> None:
    """Refuses by name what no calendar or PostgreSQL text can hold, before anything is compared or written."""
    for value in body.model_dump().values():
        for v in (list(value) if isinstance(value, list) else [value]):
            for x in (v.values() if isinstance(v, dict) else [v]):
                if isinstance(x, str) and "\x00" in x:
                    _bad("text holds a sign that cannot be stored")
                if isinstance(x, date) and not 2000 <= x.year < 2100:
                    _bad("date is outside the calendar in use")
                if isinstance(x, int) and abs(x) >= 2 ** 31:
                    _bad("number is too large to be stored")


def _uuid() -> str:
    return str(uuid.uuid4())


def _hash(body: Input):
    data = body.model_dump(mode="json", exclude={"request_key"})
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def _replay(s, tenant, model, body):
    old = s.scalar(select(model).where(model.tenant_id == tenant, model.request_key == body.request_key))
    if old is not None and old.request_hash != _hash(body):
        raise services.Conflict("request key was used for different PEOPLE evidence")
    return old


def _staff(s, tenant, staff_id, *, active=True, lock=False):
    """``lock="work"``: working time waits for working time and clock presses, but a sale only refers to the row and goes on."""
    q = select(Staff).where(Staff.tenant_id == tenant, Staff.id == staff_id)
    if lock:
        q = q.with_for_update(key_share=lock == "work")
    st = s.scalar(q)
    if st is None:
        raise services.NotFound("staff member not found")
    if active and not st.active:
        raise services.Conflict("inactive staff cannot be scheduled for new work")
    return st


def _location(s, tenant, location_id, lock=False):
    q = select(Location).where(Location.tenant_id == tenant, Location.id == location_id)
    row = s.scalar(q.with_for_update(key_share=lock == "work") if lock else q)
    if row is None:
        raise services.NotFound("location not found")
    return row


def _scope(location, position):
    if location is None:
        if position != "*":
            raise ValueError("global agreement uses the default position")
        return "*"
    if not position or position == "*":
        raise ValueError("place-specific agreement needs a position")
    return f"{location}:{position.casefold()}"


def _as_rate(term):
    if term is None:
        return None
    return calc.PaySnapshot(term.id, term.kind, term.gross_cents,
                            term.employer_cost_bp, term.monthly_paid_minutes)


def resolve_term(s, tenant, staff, location, position, when, position_id=None):
    q = select(PeoplePayTerm).where(PeoplePayTerm.tenant_id == tenant,
        PeoplePayTerm.staff_id == staff, PeoplePayTerm.effective_at <= when)
    def latest(scope):
        return s.scalar(q.where(PeoplePayTerm.scope_key == scope)
                        .order_by(PeoplePayTerm.effective_at.desc(), PeoplePayTerm.id).limit(1))
    base = latest("*")
    # Monthly pay is a single global pool. A location cannot duplicate it.
    if base is None or base.kind == "monthly":
        return base
    from . import people_positions as jobs
    from .models import PeoplePositionLink
    job=jobs.find(s,tenant,position) if position_id is None else None
    jid=position_id or (job.id if job else None)
    if jid is None:return latest(_scope(location,position)) or base
    override=s.scalar(q.join(PeoplePositionLink,(PeoplePositionLink.tenant_id==PeoplePayTerm.tenant_id)&
        (PeoplePositionLink.term_id==PeoplePayTerm.id)).where(PeoplePayTerm.location_id==location,
        PeoplePositionLink.position_id==jid).order_by(PeoplePayTerm.effective_at.desc(),PeoplePayTerm.id).limit(1))
    return override or base


_UNLOADED_JOB=object()
def term_out(t,position_id=_UNLOADED_JOB):
    from . import people_positions as jobs
    from sqlalchemy.orm import object_session
    if position_id is _UNLOADED_JOB:
        position_id=jobs.linked_id(object_session(t),t.tenant_id,term_id=t.id) if object_session(t) else None
    return {"position_id":position_id,"id": t.id, "staff_id": t.staff_id, "location_id": t.location_id, "position": t.position,
            "effective_at": t.effective_at.isoformat(), "kind": t.kind, "gross_cents": t.gross_cents,
            "employer_cost_bp": t.employer_cost_bp, "monthly_paid_minutes": t.monthly_paid_minutes,
            "created_at": t.created_at.isoformat()}


def save_term(s: Session, tenant: str, body: TermIn, actor: str, now: datetime):
    old = _replay(s, tenant, PeoplePayTerm, body)
    if old is not None:
        return old
    _staff(s, tenant, body.staff_id, lock=True)
    old = _replay(s, tenant, PeoplePayTerm, body)
    if old is not None:
        return old
    if body.location_id is not None:
        _location(s, tenant, body.location_id)
    from . import people_positions as jobs
    from .models import PeoplePositionLink
    job=None
    try:
        effective = calc.utc(body.effective_at)
        pos = body.position.strip()
        scope = _scope(body.location_id, pos)
        if body.location_id is None and body.position_id is not None:raise ValueError("global agreement has no job identity")
        if body.location_id is not None:
            job=jobs.resolve(s,tenant,pos,body.position_id,now,actor,allow_create=body.create_position)
            pos=job.name
            scope=f"{body.location_id}:{job.id}"
        calc.PaySnapshot("new", body.kind, body.gross_cents, body.employer_cost_bp, body.monthly_paid_minutes)
        if body.kind == "monthly" and scope != "*":
            raise ValueError("monthly salary belongs to the employee, not a location")
        if scope != "*":
            base = resolve_term(s, tenant, body.staff_id, body.location_id, pos, effective,job.id if job else None)
            if base is None or base.kind != "hourly":
                raise ValueError("location hourly rate needs an hourly base agreement")
    except ValueError as exc:
        _bad(str(exc))
    if s.scalar(select(PeoplePayTerm.id).where(PeoplePayTerm.tenant_id == tenant,
                PeoplePayTerm.staff_id == body.staff_id, PeoplePayTerm.scope_key == scope,
                PeoplePayTerm.effective_at == effective)) is not None:
        raise services.Conflict("a term already starts at that exact time")
    if job and s.scalar(select(PeoplePayTerm.id).join(PeoplePositionLink,PeoplePositionLink.term_id==PeoplePayTerm.id)
        .where(PeoplePayTerm.tenant_id==tenant,PeoplePositionLink.tenant_id==tenant,PeoplePayTerm.staff_id==body.staff_id,
        PeoplePayTerm.location_id==body.location_id,PeoplePositionLink.position_id==job.id,PeoplePayTerm.effective_at==effective)) is not None:
        raise services.Conflict("a term already starts at that exact time")
    row = PeoplePayTerm(id=_uuid(), tenant_id=tenant, staff_id=body.staff_id, location_id=body.location_id,
                        position=pos, scope_key=scope, effective_at=effective, kind=body.kind,
                        gross_cents=body.gross_cents, employer_cost_bp=body.employer_cost_bp,
                        monthly_paid_minutes=body.monthly_paid_minutes, request_key=body.request_key,
                        request_hash=_hash(body), created_by=actor, created_at=now)
    s.add(row); s.flush()
    if job:jobs.link(s,tenant,body.staff_id,job.id,term_id=row.id)
    return row


def terms(s, tenant, staff_id=None):
    q = select(PeoplePayTerm).where(PeoplePayTerm.tenant_id == tenant)
    if staff_id is not None:
        q = q.where(PeoplePayTerm.staff_id == staff_id)
    rows=list(s.scalars(q.order_by(PeoplePayTerm.staff_id, PeoplePayTerm.effective_at.desc())))
    from . import people_positions as jobs
    ids=jobs.linked_ids(s,tenant,[r.id for r in rows],kind="term")
    return [term_out(t,ids.get(t.id)) for t in rows]


def latest_work(s, tenant, *, staff_id=None, kind=None):
    # Choose latest revision BEFORE location/date/status filters; a moved/cancelled
    # row must not reappear through its old location or old date.
    q = select(PeopleWorkRevision).where(PeopleWorkRevision.tenant_id == tenant)
    if staff_id is not None: q = q.where(PeopleWorkRevision.staff_id == staff_id)
    if kind is not None: q = q.where(PeopleWorkRevision.kind == kind)
    rows = {}
    for r in s.scalars(q.order_by(PeopleWorkRevision.series_id, PeopleWorkRevision.revision.desc())):
        rows.setdefault(r.series_id, r)
    return list(rows.values())


def _segment(r, term):
    return calc.WorkSegment(r.series_id, r.staff_id, str(r.location_id), r.position,
        r.starts_at, r.ends_at, tuple((datetime.fromisoformat(x["start"]), datetime.fromisoformat(x["end"]) if x["end"] else None)
                                    for x in json.loads(r.unpaid_breaks_json) if not x.get("paid",False)),
        _as_rate(term), r.status == "approved")


def save_work(s: Session, tenant: str, body: WorkIn, actor: str, now: datetime, *, moving: frozenset = frozenset()):
    """One version of one shift. Locks: the employee, then (actual time) the places in the order of their ids; the clock
    takes them in the same order. ``moving``: planned shifts that the caller changes in this same transaction and checks
    together afterwards (``check_plans``); where they stood before does not stand in the way."""
    storable(body)
    old = _replay(s, tenant, PeopleWorkRevision, body)
    if old is not None:
        return old
    _staff(s, tenant, body.staff_id, active=body.series_id is None, lock="work")
    _location(s, tenant, body.location_id)
    old = _replay(s, tenant, PeopleWorkRevision, body)
    if old is not None:
        return old
    latest = latest_work(s, tenant, staff_id=body.staff_id, kind=body.kind)
    prev = next((r for r in latest if r.series_id == body.series_id), None)
    # Serialize actual changes with a location's no-work declaration and close.
    # Lock both old and new locations in a deterministic order for a relocation.
    if body.kind=="attendance":
        for ident in sorted({body.location_id,*([prev.location_id] if prev else [])}):
            _location(s,tenant,ident,lock="work")
    if body.series_id is not None and prev is None:
        raise services.NotFound("work series not found")
    if body.expected_revision != (prev.revision if prev else 0):
        raise services.Conflict("work changed; refresh before saving")
    if prev is None and body.status == "cancelled":
        _bad("cannot cancel missing work")
    if prev and prev.status == "cancelled":
        raise services.Conflict("cancelled work is immutable; create a new series")
    if prev and prev.status == "approved" and not body.correction_note.strip():
        _bad("reason required to correct approved work")
    from . import people_positions as jobs
    prior_id=jobs.linked_id(s,tenant,work_revision_id=prev.id) if prev else None
    try:
        start = calc.utc(body.starts_at)
        end = calc.utc(body.ends_at) if body.ends_at else None
        pos = body.position.strip()
        job=jobs.resolve(s,tenant,pos,body.position_id,now,actor,allow_inactive=prior_id,allow_create=body.create_position)
        if not job.active and (prev is None or prev.starts_at!=start or prev.location_id!=body.location_id):raise services.Conflict("archived job may only be corrected at its original time and place")
        pos=prev.position if prev and prior_id==job.id and body.kind=="attendance" else job.name
        if body.kind == "plan" and end is None:
            raise ValueError("planned work needs an end")
        if body.kind == "attendance" and (start > now or (end and end > now)):
            raise ValueError("actual work cannot be in the future")
        if end and calc.seconds(start, end) > 24 * 3600:
            raise ValueError("split work longer than 24h")
        breaks = [(calc.utc(b.start), calc.utc(b.end) if b.end else None, b.paid) for b in body.breaks]
        # Validate all recorded breaks, not merely the unpaid part used for cost.
        calc.WorkSegment("validate",body.staff_id,str(body.location_id),pos,start,end,
                         tuple((a,b) for a,b,_paid in breaks),None,body.status=="approved")
        # Preserve frozen term for the same actual segment across completion/approval.
        same = prev and (prev.location_id, prior_id, prev.starts_at) == (body.location_id, job.id, start)
        term = (s.scalar(select(PeoplePayTerm).where(PeoplePayTerm.tenant_id == tenant,
                    PeoplePayTerm.id == prev.pay_term_id)) if same and prev.pay_term_id else
                None if same else resolve_term(s, tenant, body.staff_id, body.location_id, pos, start,job.id))
        if end is not None:
            at_end = resolve_term(s, tenant, body.staff_id, body.location_id, pos, end - timedelta(seconds=1),job.id)
            if (at_end.id if at_end else None) != (term.id if term else None) and (not same or (at_end and at_end.effective_at > start)):
                raise ValueError("split work at the effective pay change")
        series = prev.series_id if prev else _uuid()
        seg = calc.WorkSegment(series, body.staff_id, str(body.location_id), pos, start, end,
                               tuple((a,b) for a,b,paid in breaks if not paid), _as_rate(term), body.status == "approved")
        if body.status != "cancelled":
            other = [_segment(r, None) for r in latest if r.series_id != series and r.series_id not in moving and r.status != "cancelled"]
            calc.check_segments(other + [seg])
            if body.kind=="plan" and body.status=="approved":
                from .people_portal import published
                existing=[_segment(r,None) for r,_ in published(s,tenant,body.staff_id).values()
                          if r.series_id!=series and r.series_id not in moving and r.status=="approved"]
                calc.check_segments(existing+[seg])
    except ValueError as exc:
        _bad(str(exc))
    row = PeopleWorkRevision(id=_uuid(), tenant_id=tenant, staff_id=body.staff_id,
        location_id=body.location_id, position=pos, series_id=series,
        revision=(prev.revision+1 if prev else 1), kind=body.kind, status=body.status,
        starts_at=start, ends_at=end, unpaid_breaks_json=json.dumps(
            [{"start":a.isoformat(),"end":b.isoformat() if b else None,"paid":paid} for a,b,paid in breaks]),
        correction_note=body.correction_note.strip(), pay_term_id=term.id if term else None, request_key=body.request_key, request_hash=_hash(body),
        created_by=actor, created_at=now)
    s.add(row); s.flush()
    jobs.link(s,tenant,body.staff_id,job.id,work_revision_id=row.id)
    told(s,tenant,row.location_id,row.kind,row.series_id,row.revision,now)
    return row


def check_plans(s, tenant, staff_id):
    """Everything planned for the person, as it stands and as it is published, holds together."""
    from .people_portal import published
    for rows in ([r for r in latest_work(s, tenant, staff_id=staff_id, kind="plan") if r.status != "cancelled"],
                 [r for r, _ in published(s, tenant, staff_id).values() if r.status == "approved"]):
        try:
            calc.check_segments([_segment(r, None) for r in rows])
        except ValueError as exc:
            _bad(str(exc))


def work_out(r,position_id=_UNLOADED_JOB):
    from . import people_positions as jobs
    from sqlalchemy.orm import object_session
    if position_id is _UNLOADED_JOB:
        position_id=jobs.linked_id(object_session(r),r.tenant_id,work_revision_id=r.id) if object_session(r) else None
    return {"position_id":position_id,"id": r.id, "staff_id":r.staff_id,"location_id":r.location_id,"position":r.position,
            "series_id":r.series_id,"revision":r.revision,"kind":r.kind,"status":r.status,
            "starts_at":r.starts_at.isoformat(),"ends_at":r.ends_at.isoformat() if r.ends_at else None,
            "breaks":json.loads(r.unpaid_breaks_json),"pay_term_id":r.pay_term_id, "correction_note":r.correction_note,
            "created_at":r.created_at.isoformat()}


def cost_out(r):
    return {"id":r.id,"location_id":r.location_id,"business_date":r.business_date.isoformat(),
            "category":r.category,"revision":r.revision,"amount_cents":r.amount_cents,
            "status":r.status,"note":r.note}


def told(s, tenant, location_id, kind, ref, version, now):
    """Open views of the week and of the working time read themselves again. Never who, when or for how much."""
    events.emit(s, tenant_id=tenant, type="people.work.changed", payload={"kind": kind}, aggregate_type="people.work",
                aggregate_id=ref, aggregate_version=version, location_id=location_id, now=now)


def save_day_cost(s, tenant, body: DayCostIn, actor, now):
    _location(s, tenant, body.location_id, lock=True)
    old = _replay(s, tenant, PeopleDayCostRevision, body)
    if old is not None: return old
    prev = s.scalar(select(PeopleDayCostRevision).where(PeopleDayCostRevision.tenant_id == tenant,
            PeopleDayCostRevision.location_id == body.location_id,
            PeopleDayCostRevision.business_date == body.business_date, PeopleDayCostRevision.category == body.category)
            .order_by(PeopleDayCostRevision.revision.desc()).limit(1))
    if body.expected_revision != (prev.revision if prev else 0):
        raise services.Conflict("day cost changed; refresh before saving")
    if prev and prev.status == "confirmed" and not body.note.strip():
        _bad("reason required to correct confirmed expense")
    row = PeopleDayCostRevision(id=_uuid(), tenant_id=tenant, location_id=body.location_id,
        business_date=body.business_date, category=body.category, revision=prev.revision+1 if prev else 1,
        amount_cents=body.amount_cents, status=body.status, note=body.note.strip(),
        request_key=body.request_key, request_hash=_hash(body),created_by=actor,created_at=now)
    s.add(row); s.flush()
    return row


def day_costs(s, tenant, day):
    rows = {}
    for r in s.scalars(select(PeopleDayCostRevision).where(PeopleDayCostRevision.tenant_id == tenant,
            PeopleDayCostRevision.business_date == day).order_by(PeopleDayCostRevision.revision.desc())):
        rows.setdefault((r.location_id,r.category),r)
    return rows


def business_window(day: date, settings: Settings):
    tz = ZoneInfo(settings.business_timezone)
    start = datetime.combine(day, time(settings.business_day_cutoff_hour), tzinfo=tz)
    end = datetime.combine(day+timedelta(days=1), time(settings.business_day_cutoff_hour), tzinfo=tz)
    return start,end


def labour_day(s, tenant, day, now, settings, *, kind="attendance", to_now=True):
    start,end=business_window(day,settings)
    rows=[r for r in latest_work(s,tenant,kind=kind) if r.status != "cancelled"]
    term_ids={r.pay_term_id for r in rows if r.pay_term_id}
    term_map={p.id:p for p in s.scalars(select(PeoplePayTerm).where(PeoplePayTerm.tenant_id==tenant,
                                                           PeoplePayTerm.id.in_(term_ids)))}
    return calc.daily_labour([_segment(r,term_map.get(r.pay_term_id)) for r in rows], start,end,
                            now.replace(microsecond=0) if to_now else end)



def recurring_out(r):
    return {"id":r.id,"location_id":r.location_id,"category":r.category,
            "effective_from":r.effective_from.isoformat(),"monthly_cents":r.monthly_cents,
            "active":r.active,"note":r.note}


def recurring_costs(s,tenant,day=None):
    q=select(PeopleRecurringCost).where(PeopleRecurringCost.tenant_id==tenant)
    if day is not None:
        q=q.where(PeopleRecurringCost.effective_from<=day)
    rows={}
    for r in s.scalars(q.order_by(PeopleRecurringCost.effective_from.desc(),PeopleRecurringCost.id)):
        rows.setdefault((r.location_id,r.category),r)
    return rows


def save_recurring(s,tenant,body,actor,now):
    _location(s,tenant,body.location_id,lock=True)
    old=_replay(s,tenant,PeopleRecurringCost,body)
    if old is not None:return old
    if s.scalar(select(PeopleRecurringCost.id).where(PeopleRecurringCost.tenant_id==tenant,
            PeopleRecurringCost.location_id==body.location_id,PeopleRecurringCost.category==body.category,
            PeopleRecurringCost.effective_from==body.effective_from)) is not None:
        raise services.Conflict("a recurring cost version already starts that day")
    row=PeopleRecurringCost(id=_uuid(),tenant_id=tenant,location_id=body.location_id,
        category=body.category,effective_from=body.effective_from,monthly_cents=body.monthly_cents,
        active=body.active,note=body.note.strip(),request_key=body.request_key,
        request_hash=_hash(body),created_by=actor,created_at=now)
    s.add(row);s.flush();return row


def close_out(r):
    return {"id":r.id,"location_id":r.location_id,"business_date":r.business_date.isoformat(),
            "revision":r.revision,"status":r.status,"reason":r.reason,
            "snapshot":json.loads(r.snapshot_json),"snapshot_hash":r.snapshot_hash,
            "created_at":r.created_at.isoformat()}


def result_closes(s,tenant,day):
    rows={}
    for r in s.scalars(select(PeopleResultClose).where(PeopleResultClose.tenant_id==tenant,
                    PeopleResultClose.business_date==day).order_by(PeopleResultClose.revision.desc())):
        rows.setdefault(r.location_id,r)
    return rows


def save_result_close(s,tenant,body,actor,now,settings):
    _location(s,tenant,body.location_id,lock=True)
    old=_replay(s,tenant,PeopleResultClose,body)
    if old is not None:return old
    prev=result_closes(s,tenant,body.business_date).get(body.location_id)
    if body.expected_revision!=(prev.revision if prev else 0):
        raise services.Conflict("day close changed; refresh")
    if prev and not body.reason.strip():_bad("reason required to revise a closed result")
    # Day closure is an immutable management snapshot, never a payroll or GL posting.
    report=day_profit(s,tenant,body.business_date,now,settings)
    row=next((x for x in report["places"] if x["location_id"]==body.location_id),None)
    if row is None:raise services.NotFound("location not found")
    if not row["pos_day_closed"] or row["operating_result_cents"] is None:
        raise services.Conflict("POS day is not closed or result evidence is incomplete")
    if row["review_hash"]!=body.expected_evidence_hash:
        raise services.Conflict("result evidence changed; refresh and review the new amount")
    if row["zero_work_conflict"]:
        raise services.Conflict("late work conflicts with no-work declaration; withdraw it before closing")
    if row["open_attendance_count"]:
        raise services.Conflict("finish open attendance before closing the result")
    if row["clock_pending_count"]:
        raise services.Conflict("review raw clock observations before closing the result")
    if not body.confirm_attendance_complete or not body.confirm_expenses_complete:
        raise services.Conflict("review all actual work and expenses before closing")
    if not row["ready_to_confirm"] and not body.allow_provisional:
        raise services.Conflict("estimated costs remain; close only explicitly as provisional")
    # The snapshot excludes the previous snapshot itself.
    row={k:v for k,v in row.items() if k not in ("last_close","change_since_close_cents")}
    encoded=json.dumps(row,ensure_ascii=False,sort_keys=True,separators=(",",":"))
    rec=PeopleResultClose(id=_uuid(),tenant_id=tenant,location_id=body.location_id,
        business_date=body.business_date,revision=prev.revision+1 if prev else 1,snapshot_json=encoded,
        snapshot_hash=hashlib.sha256(encoded.encode()).hexdigest(),
        status="confirmed" if row["ready_to_confirm"] else "provisional",reason=body.reason.strip(),
        request_key=body.request_key,request_hash=_hash(body),created_by=actor,created_at=now)
    s.add(rec);s.flush();return rec


def live_staffing(s,tenant,day,now,settings,raw=None):
    if services.business_date_for(now,settings)!=day:
        return []
    staff={r.id:r.display_name for r in s.scalars(select(Staff).where(Staff.tenant_id==tenant))}
    locs={r.id:r.name for r in s.scalars(select(Location).where(Location.tenant_id==tenant))}
    result=[];present={}
    for r in latest_work(s,tenant,kind="attendance"):
        if r.status=="cancelled" or r.starts_at>now or (r.ends_at is not None and r.ends_at<=now):
            continue
        paused=False
        for b in json.loads(r.unpaid_breaks_json):
            if datetime.fromisoformat(b["start"])<=now and (b["end"] is None or datetime.fromisoformat(b["end"])>now):
                paused=True;break
        present[r.staff_id]=r.location_id
        result.append({"staff_id":r.staff_id,"name":staff.get(r.staff_id,"Tundmatu töötaja"),
            "location_id":r.location_id,"place":locs.get(r.location_id,"Tundmatu koht"),
            "position":r.position,"status":"on_break" if paused else "working",
            "starts_at":r.starts_at.isoformat(),"work_series_id":r.series_id})
    if raw is None:
        from .people_punch_review import period
        start,end=business_window(day,settings)
        raw=period(s,tenant,start,end)
    for r in raw:
        if r["status"]!="open":continue
        paused=bool(r.get("breaks") and r["breaks"][-1]["end"] is None)
        if r["staff_id"] not in present:present[r["staff_id"]]=r["location_id"]
        result.append({"staff_id":r["staff_id"],"name":staff.get(r["staff_id"],"Tundmatu töötaja"),
            "location_id":r["location_id"],"place":locs.get(r["location_id"],"Tundmatu koht"),
            "position":r.get("position_name") or "Amet täpsustamata",
            "status":"observed_break" if paused else "observed_working",
            "starts_at":r["starts_at"],"work_series_id":None})
    from .people_portal import published
    pubs=published(s,tenant)
    plans=[(p,"published") for p,_ in pubs.values() if p.status=="approved"]
    plans.extend((p,"draft") for p in latest_work(s,tenant,kind="plan") if p.status=="draft")
    for r,plan_state in plans:
        if r.status=="cancelled" or r.starts_at>now or r.ends_at is None or r.ends_at<=now:
            continue
        if present.get(r.staff_id)==r.location_id and any(
                x["staff_id"]==r.staff_id and x["position"]==r.position for x in result):
            continue
        result.append({"staff_id":r.staff_id,"name":staff.get(r.staff_id,"Tundmatu töötaja"),
            "location_id":r.location_id,"place":locs.get(r.location_id,"Tundmatu koht"),
            "position":r.position,"status":"working_elsewhere" if r.staff_id in present else "not_recorded",
            "starts_at":r.starts_at.isoformat(),"work_series_id":r.series_id,"plan_publication":plan_state})
    return sorted(result,key=lambda r:(r["place"],r["name"],r["status"]))


def day_profit(s: Session, tenant: str, day: date, now: datetime, settings: Settings):
    """Location result from immutable original-sale events, verified stock and management inputs.

    Keep current estimates distinct from finalized accounting. Late invoice COGS
    is attributed only through matching recorded sale shares. Unproven postings
    hold the result; known figures remain visible and are never called profit.
    """
    from sqlalchemy import func
    from . import books_stock
    from .books_mapping import MappingError
    from .models import Sale, Refund, OutboxEvent, StockMovement, LateCostShare, PriceVariance, Warehouse, DayClosure
    places = {x.id:x.name for x in s.scalars(select(Location).where(Location.tenant_id==tenant))}
    rows = {k: {"location_id":k,"name":v,"known_revenue_cents":0,"known_cogs_cents":0,
                "stock_loss_cents":0,"event_goods_cents":0,"event_goods_ids":[],"unproven_sales":0,"unproven_costs":0,
                "sale_event_ids":[],"stock_movement_ids":[],"late_cost_share_ids":[],"stock_loss_ids":[]} for k,v in places.items()}
    def affected(place, key):
        if place in rows: rows[place][key]+=1
        else:
            for r in rows.values(): r[key]+=1
    def event_for(typ, ident):
        entries=list(s.scalars(select(OutboxEvent).where(OutboxEvent.tenant_id==tenant,
                   OutboxEvent.type==typ, OutboxEvent.aggregate_id==ident)))
        return entries[0] if len(entries)==1 else None
    for model, typ, sign in ((Sale,"pos.sale.completed",1),(Refund,"pos.refund.completed",-1)):
        for doc in s.scalars(select(model).where(model.tenant_id==tenant,model.business_date==day)):
            ev=event_for(typ,doc.id)
            loc=ev.location_id if ev else None
            if ev is None or loc not in rows or doc.net_cents != doc.total_cents-doc.vat_cents:
                affected(loc,"unproven_sales");affected(loc,"unproven_costs");continue
            if model is Refund:
                original=event_for("pos.sale.completed",doc.original_sale_id)
                if original is None or original.location_id!=loc:
                    affected(loc,"unproven_sales");affected(loc,"unproven_costs");continue
            r=rows[loc];r["known_revenue_cents"]+=sign*doc.net_cents
            r["sale_event_ids"].append(ev.id)
            try:
                proof=books_stock.prove_stock_in_session(s,tenant,ev.id)
            except MappingError:
                affected(loc,"unproven_costs")
            else:
                r["known_cogs_cents"]+=proof.cogs_cents
                r["stock_movement_ids"].extend(x.id for x in proof.rows)

    # Later invoice adjustments belong to the posting business day, not
    # retroactively to the original day's report. Trace shares to original sale.
    late=list(s.execute(select(StockMovement.ref_id,StockMovement.item_id,StockMovement.warehouse_id,
        func.sum(StockMovement.cogs_cents)).where(StockMovement.tenant_id==tenant,
        StockMovement.business_date==day,StockMovement.kind=="cogs_adjustment",
        StockMovement.ref_type=="supplier_document").group_by(StockMovement.ref_id,StockMovement.item_id,StockMovement.warehouse_id)))
    warehouses=dict(s.execute(select(Warehouse.id,Warehouse.location_id).where(Warehouse.tenant_id==tenant)).all())
    for doc_id,item_id,wh,total in late:
        shares=list(s.scalars(select(LateCostShare).where(LateCostShare.tenant_id==tenant,
                LateCostShare.document_id==doc_id,LateCostShare.item_id==item_id,LateCostShare.warehouse_id==wh,
                LateCostShare.refund_id=="")))
        by_place={}
        for share in shares:
            ev=event_for("pos.sale.completed",share.sale_id)
            if ev is None or ev.location_id not in rows: break
            by_place[ev.location_id]=by_place.get(ev.location_id,0)+share.amount_cents
        else:
            if sum(by_place.values())==total and shares:
                for place,cents in by_place.items(): rows[place]["known_cogs_cents"]+=cents
                for share in shares:
                    ev=event_for("pos.sale.completed",share.sale_id)
                    rows[ev.location_id]["late_cost_share_ids"].append(share.id)
                continue
        affected(warehouses.get(wh),"unproven_costs")
    for wh in s.scalars(select(PriceVariance.warehouse_id).where(PriceVariance.tenant_id==tenant,
                                                               PriceVariance.business_date==day)):
        affected(warehouses.get(wh),"unproven_costs")
    # Write-offs and shortages are operating stock losses, not sales COGS. Goods of a catering event are neither.
    for ident,wh,value,kind in s.execute(select(StockMovement.id,StockMovement.warehouse_id,StockMovement.value_cents,StockMovement.kind).where(
            StockMovement.tenant_id==tenant,StockMovement.business_date==day,
            StockMovement.kind.in_(("write_off","count_loss","count_gain","event_use")))):
        if warehouses.get(wh) in rows:
            what="event_goods" if kind=="event_use" else "stock_loss"
            rows[warehouses[wh]][what+"_cents"]-=int(value)
            rows[warehouses[wh]][what+"_ids"].append(ident)
        else: affected(None,"unproven_costs")
    labour=labour_day(s,tenant,day,now,settings); costs=day_costs(s,tenant,day)
    planned=labour_day(s,tenant,day,now,settings,kind="plan",to_now=False)
    planned_now=labour_day(s,tenant,day,now,settings,kind="plan")
    recurring=recurring_costs(s,tenant,day); previous=result_closes(s,tenant,day)
    from .people_shared_cost import day_allocations
    shared,unallocated,shared_sources=day_allocations(s,tenant,day)
    from .people_zero_work import reviews,out as zero_out
    zeros=reviews(s,tenant,day)
    closed=dict(s.execute(select(DayClosure.location_id,DayClosure.id).where(DayClosure.tenant_id==tenant,
                                                DayClosure.business_date==day)).all())
    start_window,end_window=business_window(day,settings)
    from .people_punch_review import period as clock_period
    raw_evidence={}
    for observed in clock_period(s,tenant,start_window,end_window):
        raw_evidence.setdefault(observed["location_id"],[]).append(observed)
    work_evidence={}; open_work={}
    for wr in latest_work(s,tenant,kind="attendance"):
        if wr.status!="cancelled" and wr.starts_at<end_window and (wr.ends_at is None or wr.ends_at>start_window):
            work_evidence.setdefault(wr.location_id,[]).append(wr.id)
            if wr.ends_at is None:open_work[wr.location_id]=open_work.get(wr.location_id,0)+1
    # Financial management result is provisional unless every source is known.
    for place,r in rows.items():
        l=labour.get(str(place)); rent=costs.get((place,"rent"));other=costs.get((place,"other"))
        revenue=calc.CostEvidence(None,"missing") if r["unproven_sales"] else calc.CostEvidence(r["known_revenue_cents"],"confirmed")
        cogs=calc.CostEvidence(None,"missing") if r["unproven_costs"] else calc.CostEvidence(r["known_cogs_cents"],"confirmed")
        z=zeros.get(place)
        zero_active=bool(z and z.status=="declared" and z.no_allocated_labour)
        raw=raw_evidence.get(place,[])
        pending=[v for v in raw if v["status"] not in ("approved","explained")]
        zero_conflict=zero_active and bool(work_evidence.get(place) or pending)
        verified_zero=zero_active and not zero_conflict
        labour_cost=(calc.CostEvidence(0,"confirmed") if verified_zero else
            calc.CostEvidence(None,"missing") if not l or l["employer_cost_cents"] is None else
            calc.CostEvidence(l["employer_cost_cents"],"estimated" if l["status"]=="estimate" else "confirmed"))
        if pending:labour_cost=calc.CostEvidence(None,"missing")
        r["clock_pending_count"]=len(pending)
        r["clock_evidence"]=[{k:v[k] for k in ("source_id","source_hash","status","review_id") if k in v} for v in raw]
        r["zero_work_review"]=zero_out(z) if z else None
        r["zero_work_conflict"]=zero_conflict
        r["zero_work_verified"]=verified_zero
        def expense(explicit, category):
            if explicit:
                return calc.CostEvidence(explicit.amount_cents,explicit.status), "daily"
            rule=recurring.get((place,category))
            if rule and rule.active:
                return calc.CostEvidence(calc.monthly_daily_amount(rule.monthly_cents,day),"estimated"), "recurring"
            return calc.CostEvidence(None,"missing"), "missing"
        direct_rent,rs=expense(rent,"rent")
        direct_other,os=expense(other,"other")
        rent_shared=shared.get((place,"rent"),{"cents":0,"status":"confirmed","ids":[]})
        other_shared=shared.get((place,"other"),{"cents":0,"status":"confirmed","ids":[]})
        def combined(direct,pool):
            if direct.cents is None:return direct
            status="estimated" if direct.status=="estimated" or pool["status"]=="estimated" else "confirmed"
            return calc.CostEvidence(direct.cents+pool["cents"],status)
        re=combined(direct_rent,rent_shared)
        other_e=combined(direct_other,other_shared)
        r["shared_rent_cents"]=rent_shared["cents"]
        r["shared_other_cents"]=other_shared["cents"]
        r["shared_cost_revision_ids"]=sorted(rent_shared["ids"]+other_shared["ids"])
        oe=calc.CostEvidence(other_e.cents+r["stock_loss_cents"]+r["event_goods_cents"],other_e.status) if other_e.cents is not None else other_e
        # A POS day closure is NOT a legal payroll/operating-cost close; require
        # a separate management approval before claiming a finalized result.
        summary=calc.operating_result(revenue_net_vat=revenue,cogs=cogs,labour=labour_cost,rent=re,other=oe,confirmed_day=False)
        p=planned.get(str(place));pn=planned_now.get(str(place))
        ready = place in closed and not zero_conflict and all(e.status=="confirmed" for e in (revenue,cogs,labour_cost,re,oe))
        r.update(summary,net_revenue_cents=revenue.cents,cogs_cents=cogs.cents,labour_cents=labour_cost.cents,
                 rent_cents=re.cents,other_cents=other_e.cents,paid_seconds=l["paid_seconds"] if l else 0 if verified_zero else None,
                 staff_count=l["staff_count"] if l else 0 if verified_zero else None,pos_day_closed=place in closed,
                 labour_status=labour_cost.status,rent_source=rs,other_source=os,
                 planned_paid_seconds=p["paid_seconds"] if p else None,
                 planned_labour_cents=p["employer_cost_cents"] if p else None,
                 planned_to_now_seconds=pn["paid_seconds"] if pn else None,ready_to_confirm=ready)
        if l and l["paid_seconds"] and revenue.cents is not None:
            r["sales_per_labour_hour_cents"]=calc.half_up(calc.Fraction(revenue.cents*3600,l["paid_seconds"]))
        else:r["sales_per_labour_hour_cents"]=None
        if revenue.cents is not None and revenue.cents>0 and labour_cost.cents is not None:
            r["labour_share_bp"]=calc.half_up(calc.Fraction(labour_cost.cents*10000,revenue.cents))
        else:r["labour_share_bp"]=None
        r["work_revision_ids"]=sorted(work_evidence.get(place,[]))
        r["open_attendance_count"]=open_work.get(place,0)
        r["rent_evidence_id"]=rent.id if rent else recurring[(place,"rent")].id if (place,"rent") in recurring and direct_rent.cents is not None else None
        r["other_evidence_id"]=other.id if other else recurring[(place,"other")].id if (place,"other") in recurring and direct_other.cents is not None else None
        r["pos_day_close_id"]=closed.get(place)
        for named in ("sale_event_ids","stock_movement_ids","late_cost_share_ids","stock_loss_ids","event_goods_ids"):
            r[named].sort()
        # A reviewed result binds exact monetary values and source identities, not
        # the moving planned-to-now dashboard. Late changes require fresh review.
        evidence_keys=("location_id","net_revenue_cents","cogs_cents","labour_cents",
            "rent_cents","other_cents","stock_loss_cents","operating_result_cents",
            "labour_status","rent_source","other_source","paid_seconds","ready_to_confirm",
            "sale_event_ids","stock_movement_ids","late_cost_share_ids","stock_loss_ids",
            "work_revision_ids","rent_evidence_id","other_evidence_id","pos_day_close_id","open_attendance_count",
            "shared_cost_revision_ids","shared_rent_cents","shared_other_cents","zero_work_review","zero_work_conflict","zero_work_verified")
        if raw:evidence_keys+=("clock_evidence","clock_pending_count")
        if r["event_goods_ids"]:evidence_keys+=("event_goods_cents","event_goods_ids")
        encoded=json.dumps({"day":day.isoformat(),**{k:r[k] for k in evidence_keys}},sort_keys=True,separators=(",",":"))
        r["review_hash"]=hashlib.sha256(encoded.encode()).hexdigest()
        prev=previous.get(place)
        if prev:
            recorded=json.loads(prev.snapshot_json)["operating_result_cents"]
            r["last_close"]=close_out(prev)
            r["change_since_close_cents"]=None if r["operating_result_cents"] is None else r["operating_result_cents"]-recorded
        else:r["last_close"]=None;r["change_since_close_cents"]=None
    return {"business_date":day.isoformat(),"current_business_date":services.business_date_for(now,settings).isoformat(),"as_of":now.isoformat(),
            "places":sorted(rows.values(),key=lambda r:(r["name"],r["location_id"])),
            "staffing":live_staffing(s,tenant,day,now,settings,[v for values in raw_evidence.values() for v in values]),
            "shared_unallocated":unallocated,"shared_cost_sources":shared_sources,
            "settlement":"management estimate; not statutory payroll or confirmed accounts"}
