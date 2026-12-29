"""Review authenticated raw clock evidence into the existing attendance ledger.

A schedule is a plan. The clock records observations. An owner review creates
one draft; separate attendance approval is the only confirmation of paid work.
"""
import hashlib
import json
from typing import Annotated,Literal
from pydantic import Field,StrictBool
from sqlalchemy import select
from . import people_admin as pa, people_positions as jobs, people_punch_store as clock, services
from .models import PeoplePunchObservation as Raw,PeoplePunchReview as Review,PeopleWorkRevision,PeoplePosition
from .people_punch import replay,PunchConflict

class ReviewIn(pa.Input):
    source_id: Annotated[str,Field(min_length=1,max_length=36)]
    source_hash: Annotated[str,Field(pattern=r"^[a-f0-9]{64}$")]
    action: Literal["attendance_draft","held_explained"]
    breaks_paid: list[StrictBool]=Field(default_factory=list,max_length=20)
    position_id: str | None=None
    note: str=Field(default="",max_length=300)

def _proof(rows):
    data=[{"id":r.id,"request_hash":r.request_hash,"sequence":r.sequence,"state":r.state,
           "staff_id":r.staff_id,"location_id":r.location_id,"device_id":r.device_id,
           "recorded_at":r.recorded_at.isoformat(),"kind":r.kind,"reason":r.reason,
           "position_id":r.position_id,"plan_revision_id":r.plan_revision_id,"pay_term_id":r.pay_term_id}
          for r in rows]
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(",",":")).encode()).hexdigest()

def _project(rows,tenant,staff):
    try:return replay([clock._event(r) for r in rows if r.state=="accepted"],tenant_id=tenant,staff_id=staff)
    except PunchConflict as exc:raise services.Conflict("stored clock history requires reconciliation") from exc

def _source(shift,by_key):
    return [by_key[k] for k in shift.source_event_ids]

def _status(review,current,original):
    if not review:return "unreviewed"
    if review.outcome=="held_explained":return "explained"
    if current is None or original is None:return "inconsistent"
    if current.status=="cancelled":return "inconsistent"
    fields=("staff_id","location_id","position","starts_at","ends_at","unpaid_breaks_json","pay_term_id")
    if any(getattr(current,k)!=getattr(original,k) for k in fields):return "inconsistent"
    return "approved" if current.status=="approved" else "draft"

def period(s,tenant,start,end,staff_id=None):
    q=select(Raw).where(Raw.tenant_id==tenant)
    if staff_id is not None:q=q.where(Raw.staff_id==staff_id)
    all_rows={}
    for row in s.scalars(q.order_by(Raw.staff_id,Raw.sequence)):
        all_rows.setdefault(row.staff_id,[]).append(row)
    rq=select(Review).where(Review.tenant_id==tenant)
    wq=select(PeopleWorkRevision).where(PeopleWorkRevision.tenant_id==tenant)
    if staff_id is not None:
        rq=rq.where(Review.staff_id==staff_id);wq=wq.where(PeopleWorkRevision.staff_id==staff_id)
    reviews={r.source_id:r for r in s.scalars(rq)}
    revisions={r.id:r for r in s.scalars(wq)}
    latest={r.series_id:r for r in pa.latest_work(s,tenant,kind="attendance",staff_id=staff_id)}
    result=[]
    for staff,rows in all_rows.items():
        by_key={r.request_key:r for r in rows}
        projection=_project(rows,tenant,staff)
        for shift in (*projection.shifts,*([projection.open_shift] if projection.open_shift else [])):
            if shift.start_at>=end or (shift.end_at is not None and shift.end_at<=start):continue
            sources=_source(shift,by_key);first=sources[0];review=reviews.get(first.id)
            original=revisions.get(review.work_revision_id) if review else None
            current=latest.get(original.series_id) if original else None
            state="open" if shift.end_at is None else "inconsistent" if review and review.source_hash!=_proof(sources) else _status(review,current,original)
            plan=revisions.get(first.plan_revision_id)
            result.append({"source_id":first.id,"source_hash":_proof(sources),"staff_id":staff,"location_id":shift.location_id,
                "position_id":shift.position_id,"position_name":first.position_name or (original.position if original else None),"plan_revision_id":first.plan_revision_id,
                "starts_at":shift.start_at.isoformat(),"ends_at":shift.end_at.isoformat() if shift.end_at else None,
                "breaks":[{"start":b.start_at.isoformat(),"end":b.end_at.isoformat() if b.end_at else None} for b in shift.breaks],
                "planned_start":plan.starts_at.isoformat() if plan else None,"planned_end":plan.ends_at.isoformat() if plan and plan.ends_at else None,
                "status":state,"review_id":review.id if review else None,"work_series_id":original.series_id if original else None})
        for row in rows:
            if row.state=="held" and start<=row.recorded_at<end:
                result.append({"source_id":row.id,"source_hash":_proof([row]),"staff_id":staff,"location_id":row.location_id,
                               "starts_at":row.recorded_at.isoformat(),"status":"explained" if row.id in reviews and reviews[row.id].source_hash==_proof([row]) else "held","review_id":reviews[row.id].id if row.id in reviews else None,"reason":row.reason})
    return sorted(result,key=lambda r:(r["starts_at"],r["source_id"]))

def pending_by_location(s,tenant,start,end):
    result={}
    for r in period(s,tenant,start,end):
        if r["status"] not in ("approved","explained"):
            result.setdefault(r["location_id"],[]).append(r)
    return result

def save(s,tenant,body,actor,now):
    pa.storable(body)
    old=pa._replay(s,tenant,Review,body)
    if old:return old
    source=s.scalar(select(Raw).where(Raw.tenant_id==tenant,Raw.id==body.source_id))
    if not source:raise services.NotFound("clock source not found")
    pa._staff(s,tenant,source.staff_id,active=False,lock="work")
    pa._location(s,tenant,source.location_id,lock="work")
    old=pa._replay(s,tenant,Review,body)
    if old:return old
    if s.scalar(select(Review.id).where(Review.tenant_id==tenant,Review.source_id==source.id)):
        raise services.Conflict("clock source already reviewed")
    note=body.note.strip()
    work=None
    if body.action=="held_explained":
        if source.state!="held" or len(note)<3 or body.breaks_paid or body.position_id:
            raise services.DomainError("held observation needs an explicit explanation and no payable work")
        if _proof([source])!=body.source_hash:raise services.Conflict("clock source changed")
    else:
        rows=clock._rows(s,tenant,source.staff_id)
        projection=_project(rows,tenant,source.staff_id)
        by_key={r.request_key:r for r in rows}
        shift=next((x for x in projection.shifts if by_key[x.source_event_ids[0]].id==source.id),None)
        if shift is None:raise services.Conflict("only a completed observed shift may create attendance")
        if _proof(_source(shift,by_key))!=body.source_hash:raise services.Conflict("clock source changed")
        if len(shift.breaks)!=len(body.breaks_paid):raise services.DomainError("classify every observed break explicitly")
        jid=source.position_id or body.position_id
        if not jid or (source.position_id and body.position_id and source.position_id!=body.position_id):
            raise services.DomainError("use the observed job or explicitly resolve missing job")
        if not source.position_id and len(note)<3:raise services.DomainError("missing job needs an explicit explanation")
        job=s.scalar(select(PeoplePosition).where(PeoplePosition.tenant_id==tenant,PeoplePosition.id==jid,PeoplePosition.active.is_(True)))
        if not job:raise services.NotFound("active job not found")
        current=pa.resolve_term(s,tenant,source.staff_id,source.location_id,job.name,shift.start_at,jid)
        if current is None or (source.position_id and current.id!=source.pay_term_id):
            raise services.Conflict("pay evidence missing or changed; resolve explicitly before review")
        data=pa.WorkIn(request_key="punch-"+source.id,staff_id=source.staff_id,location_id=source.location_id,
            position=job.name,position_id=jid,kind="attendance",status="draft",
            starts_at=shift.start_at,ends_at=shift.end_at,
            breaks=[pa.BreakIn(start=b.start_at,end=b.end_at,paid=paid) for b,paid in zip(shift.breaks,body.breaks_paid)],
            correction_note=note or "Observed clock evidence reviewed; approval pending")
        work=pa.save_work(s,tenant,data,actor,now)
        if work.pay_term_id!=current.id:raise services.Conflict("attendance pay evidence changed")
    r=Review(id=pa._uuid(),tenant_id=tenant,staff_id=source.staff_id,source_id=source.id,source_hash=body.source_hash,
        outcome=body.action,work_revision_id=work.id if work else None,note=note,
        request_key=body.request_key,request_hash=pa._hash(body),created_by=actor,created_at=now)
    s.add(r);s.flush();return r

def out(r):
    return {"id":r.id,"source_id":r.source_id,"source_hash":r.source_hash,"outcome":r.outcome,
            "work_revision_id":r.work_revision_id,"created_at":r.created_at.isoformat()}
