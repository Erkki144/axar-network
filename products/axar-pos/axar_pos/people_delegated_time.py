"""Location-scoped observed-time review and separate exact draft approval.

No wage fields, manual time changes, contracts or payroll functions are
available here. A manager cannot review or approve their own clock evidence.
"""
from typing import Annotated
from pydantic import Field
from sqlalchemy import select
from . import people_access as access,people_admin as pa,people_punch_review as review,people_punch_store as clock,people_positions as jobs,services,auth
from .models import Staff,PeoplePunchObservation as Raw,PeoplePunchReview as Review,PeopleWorkRevision as Work

class ApproveIn(pa.Input):
    series_id: Annotated[str,Field(min_length=1,max_length=36)]
    expected_revision: pa.Rev
    note: str=Field(default="",max_length=300)

def _lock_pair(s,who,target):
    if who.demo or who.kind!="admin" or not who.mfa:raise services.Forbidden("Office authentication required")
    if target==who.staff_id:raise services.Forbidden("your own work requires another reviewer")
    held={st.id:st for st in s.scalars(select(Staff).where(Staff.tenant_id==who.tenant_id,
            Staff.id.in_({who.staff_id,target})).order_by(Staff.id).with_for_update().execution_options(populate_existing=True))}
    if who.staff_id not in held or not held[who.staff_id].active or target not in held:
        raise services.NotFound("employee not available")
    if any(r.role=="owner" for r in held[target].roles) and "owner" not in who.roles:
        raise services.Forbidden("owner work requires owner review")

def _current(s,tenant,series):
    return s.scalar(select(Work).where(Work.tenant_id==tenant,Work.series_id==series,Work.kind=="attendance")
                    .order_by(Work.revision.desc()).limit(1))

def queue(s,who,start,end):
    matrix=access.effective(s,who)
    places={loc for loc,rights in (matrix or {}).items() if rights["attendance_review"] or rights["attendance_approve"]}
    if not places:return []
    revs={r.series_id:r for r in pa.latest_work(s,who.tenant_id,kind="attendance")}
    result=[]
    for row in review.period(s,who.tenant_id,start,end):
        loc=row["location_id"]
        if loc not in places:continue
        current=revs.get(row.get("work_series_id"))
        own=row["staff_id"]==who.staff_id
        rights=matrix[loc]
        result.append({**row,"can_review":not own and rights["attendance_review"] and row["status"] in ("held","unreviewed"),
                       "can_approve":not own and rights["attendance_approve"] and row["status"]=="draft",
                       "work_revision":current.revision if current else None})
    return result

def review_source(s,who,body,now):
    source=s.scalar(select(Raw).where(Raw.tenant_id==who.tenant_id,Raw.id==body.source_id))
    if source is None:raise services.NotFound("clock observation not found")
    _lock_pair(s,who,source.staff_id)
    access._require(s,who,source.location_id,"attendance_review")
    old=pa._replay(s,who.tenant_id,Review,body)
    r=review.save(s,who.tenant_id,body,who.staff_id,now)
    if old is None:
        auth.audit(s,now,"people.time.review","ok",tenant_id=who.tenant_id,staff_id=who.staff_id,
                   session_id=who.session_id,detail=f"clock-review={r.id}")
    return review.out(r)

def approve(s,who,body,now):
    current=_current(s,who.tenant_id,body.series_id)
    if current is None:raise services.NotFound("attendance draft not found")
    _lock_pair(s,who,current.staff_id)
    # Current state after the staff lock, not the pre-lock selection.
    current=_current(s,who.tenant_id,body.series_id)
    access._require(s,who,current.location_id,"attendance_approve")
    if current.status=="approved" and current.revision==body.expected_revision+1 and current.request_key==body.request_key and current.created_by==who.staff_id:
        # Exact response retry: verify the same reason before returning.
        if current.correction_note!=(body.note.strip() or "Observed clock draft approved"):
            raise services.Conflict("approval request changed")
        return {"series_id":current.series_id,"revision":current.revision,"status":current.status}
    if current.status!="draft" or current.revision!=body.expected_revision:
        raise services.Conflict("attendance draft changed; refresh")
    # Locate the immutable initial review/draft for this exact series.
    original=s.scalar(select(Work).where(Work.tenant_id==who.tenant_id,Work.series_id==current.series_id,Work.revision==1))
    proof=s.scalar(select(Review).where(Review.tenant_id==who.tenant_id,Review.staff_id==current.staff_id,
                                        Review.work_revision_id==original.id,Review.outcome=="attendance_draft")) if original else None
    if proof is None or review._status(proof,current,original)!="draft":
        raise services.Conflict("only unchanged, reviewed clock attendance can be approved here")
    source=s.scalar(select(Raw).where(Raw.tenant_id==who.tenant_id,Raw.id==proof.source_id))
    if source is None or source.location_id!=current.location_id or source.staff_id!=current.staff_id:
        raise services.Conflict("clock source needs owner reconciliation")
    rows=clock._rows(s,who.tenant_id,current.staff_id)
    projection=review._project(rows,who.tenant_id,current.staff_id)
    by_key={r.request_key:r for r in rows}
    shift=next((x for x in projection.shifts if by_key[x.source_event_ids[0]].id==source.id),None)
    if shift is None or review._proof(review._source(shift,by_key))!=proof.source_hash:
        raise services.Conflict("clock evidence needs owner reconciliation")
    import json
    jid=jobs.linked_id(s,who.tenant_id,work_revision_id=current.id)
    data=pa.WorkIn(request_key=body.request_key,staff_id=current.staff_id,location_id=current.location_id,
        position=current.position,position_id=jid,kind="attendance",status="approved",series_id=current.series_id,
        expected_revision=current.revision,starts_at=current.starts_at,ends_at=current.ends_at,
        breaks=[pa.BreakIn.model_validate(x) for x in json.loads(current.unpaid_breaks_json)],
        correction_note=body.note.strip() or "Observed clock draft approved")
    approved=pa.save_work(s,who.tenant_id,data,who.staff_id,now)
    if approved.pay_term_id!=original.pay_term_id:raise services.Conflict("attendance evidence changed")
    auth.audit(s,now,"people.time.approve","ok",tenant_id=who.tenant_id,staff_id=who.staff_id,
               session_id=who.session_id,detail=f"work={approved.id}")
    return {"series_id":approved.series_id,"revision":approved.revision,"status":approved.status}
