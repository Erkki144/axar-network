"""Central online authenticated observations, not a payroll adapter.

Lock device -> staff -> location -> session. The first two match PIN login;
the staff/location pair serializes cross-site observations and Office reviews.
A source conflict is retained for review, never interpreted as approved work.
"""
from datetime import timedelta
import hashlib
import json
import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import auth, people_admin as pa, people_positions as jobs, people_portal, services
from .models import AuthSession, Device, Location, PeoplePosition, PeoplePunchObservation, Staff
from .people_punch import PunchEvent, PunchConflict, replay


class PunchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_key: Annotated[str, Field(min_length=8, max_length=64)]
    kind: Literal["start","break_start","break_end","end"]
    position_id: Annotated[str, Field(min_length=1,max_length=36)] | None = None
    plan_revision_id: Annotated[str, Field(min_length=1,max_length=36)] | None = None


def _event(row):
    return PunchEvent(row.request_key,row.tenant_id,row.staff_id,row.location_id,row.device_id,
                      row.recorded_at,row.kind,row.position_id,row.plan_revision_id)


def _rows(s, tenant, staff):
    return list(s.scalars(select(PeoplePunchObservation).where(
        PeoplePunchObservation.tenant_id==tenant,PeoplePunchObservation.staff_id==staff)
        .order_by(PeoplePunchObservation.sequence)))


def out(row):
    return {"id":row.id,"request_key":row.request_key,"sequence":row.sequence,"staff_id":row.staff_id,
            "location_id":row.location_id,"device_id":row.device_id,"kind":row.kind,
            "recorded_at":row.recorded_at.isoformat(),"state":row.state,"reason":row.reason,
            "position_id":row.position_id,"position_name":row.position_name,"plan_revision_id":row.plan_revision_id,
            "requires_review":True}


def _lock(s, model, tenant, ident):
    return s.scalar(select(model).where(model.tenant_id==tenant,model.id==ident)
                    .with_for_update().execution_options(populate_existing=True))


def _locked_source(s, who, settings):
    if who.demo or who.kind!="till" or not who.device_id or who.location_id is None or not who.session_id:
        raise services.Forbidden("time observation needs an authenticated enrolled till")
    if settings.demo_identity or settings.edge_device_id or settings.edge_state:
        raise services.Forbidden("time observation is currently central-online only")
    d=_lock(s,Device,who.tenant_id,who.device_id)
    st=_lock(s,Staff,who.tenant_id,who.staff_id)
    loc=_lock(s,Location,who.tenant_id,who.location_id)
    sess=_lock(s,AuthSession,who.tenant_id,who.session_id)
    # Re-check after acquiring locks, not just the earlier identity lookup.
    exact_now=settings.clock()
    now=pa.calc.utc(exact_now.replace(microsecond=0))
    if (d is None or st is None or loc is None or sess is None or d.revoked_at is not None
        or d.location_id!=who.location_id or d.register_id!=who.register_id
        or not auth.may_work_on(st,d) or sess.kind!="till" or sess.staff_id!=st.id
        or sess.device_id!=d.id or sess.revoked_at is not None or exact_now>=sess.expires_at
        or exact_now-sess.last_seen_at>timedelta(minutes=settings.till_idle_minutes)):
        raise auth.Unauthorized("time observation source is no longer authorized")
    return now


def record(s: Session, who, body: PunchIn, settings):
    now=_locked_source(s,who,settings)
    data={**body.model_dump(mode="json",exclude={"request_key"}),"staff":who.staff_id,
          "device":who.device_id,"location":who.location_id}
    digest=hashlib.sha256(json.dumps(data,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    old=s.scalar(select(PeoplePunchObservation).where(PeoplePunchObservation.tenant_id==who.tenant_id,
         PeoplePunchObservation.request_key==body.request_key))
    if old is not None:
        if old.request_hash!=digest:
            raise services.Conflict("punch request identity already used for different evidence")
        return old
    if body.kind!="start" and (body.position_id is not None or body.plan_revision_id is not None):
        raise services.DomainError("job and plan are selected only at shift start")
    position_id=body.position_id
    plan_id=body.plan_revision_id
    if plan_id:
        plan=next((r for r,_ in people_portal.published(s,who.tenant_id,who.staff_id).values()
                   if r.id==plan_id and r.status=="approved" and r.location_id==who.location_id),None)
        if plan is None:
            raise services.Conflict("plan is not the current published shift at this location")
        jid=jobs.linked_id(s,who.tenant_id,work_revision_id=plan.id)
        if position_id is not None and jid!=position_id:
            raise services.Conflict("job does not match the published shift")
        position_id=jid
    job=None
    if position_id is not None:
        job=s.scalar(select(PeoplePosition).where(PeoplePosition.tenant_id==who.tenant_id,
                  PeoplePosition.id==position_id,PeoplePosition.active.is_(True)))
        if job is None: raise services.NotFound("active job not found")
    term=pa.resolve_term(s,who.tenant_id,who.staff_id,who.location_id,job.name,now,job.id) if job else None
    rows=_rows(s,who.tenant_id,who.staff_id)
    row=PeoplePunchObservation(id=str(uuid.uuid4()),tenant_id=who.tenant_id,staff_id=who.staff_id,
        location_id=who.location_id,device_id=who.device_id,session_id=who.session_id,
        sequence=rows[-1].sequence+1 if rows else 1,request_key=body.request_key,request_hash=digest,
        kind=body.kind,recorded_at=now,state="accepted",reason="",position_id=position_id,
        position_name=job.name if job else None,plan_revision_id=plan_id,pay_term_id=term.id if term else None)
    try:
        # Validate existing immutable history separately; a corrupt history is
        # not a reason to append another held row or silently infer a shift.
        history=[_event(r) for r in rows if r.state=="accepted"]
        replay(history,tenant_id=who.tenant_id,staff_id=who.staff_id)
    except PunchConflict as exc:
        raise services.Conflict("stored punch history requires reconciliation") from exc
    try:
        replay(history+[_event(row)],tenant_id=who.tenant_id,staff_id=who.staff_id)
    except PunchConflict as exc:
        row.state="held"; row.reason=str(exc)
    s.add(row);s.flush()
    pa.told(s,who.tenant_id,row.location_id,"clock",row.id,1,now)
    return row


def owner_observations(s, tenant, start, end):
    return [out(r) for r in s.scalars(select(PeoplePunchObservation).where(
        PeoplePunchObservation.tenant_id==tenant,PeoplePunchObservation.recorded_at>=start,
        PeoplePunchObservation.recorded_at<end).order_by(PeoplePunchObservation.staff_id,
        PeoplePunchObservation.sequence))]


def self_status(s,who,settings):
    now=_locked_source(s,who,settings)
    rows=_rows(s,who.tenant_id,who.staff_id)
    try:projection=replay([_event(r) for r in rows if r.state=="accepted"],tenant_id=who.tenant_id,staff_id=who.staff_id)
    except PunchConflict as exc:raise services.Conflict("stored clock history requires reconciliation") from exc
    active=projection.open_shift
    same=bool(active and active.location_id==who.location_id)
    paused=bool(same and active.breaks and active.breaks[-1].end_at is None)
    if active is None:status="off"
    elif not same:status="elsewhere"
    elif paused:status="break"
    else:status="working"
    start,end=pa.business_window(services.business_date_for(now,settings),settings)
    plans=[r for r,_ in people_portal.published(s,who.tenant_id,who.staff_id).values()
           if r.status=="approved" and r.location_id==who.location_id and r.starts_at<end and r.ends_at and r.ends_at>start]
    available_jobs=list(s.scalars(select(PeoplePosition).where(PeoplePosition.tenant_id==who.tenant_id,
         PeoplePosition.active.is_(True)).order_by(PeoplePosition.name,PeoplePosition.id)))
    return {"status":status,"as_of":now.isoformat(),"started_at":active.start_at.isoformat() if same else None,
            "plans":[{"id":r.id,"position_id":jobs.linked_id(s,who.tenant_id,work_revision_id=r.id),
                      "name":r.position,"start":r.starts_at.isoformat(),"end":r.ends_at.isoformat()} for r in sorted(plans,key=lambda r:r.starts_at)],
            "jobs":[{"id":j.id,"name":j.name} for j in available_jobs]}
