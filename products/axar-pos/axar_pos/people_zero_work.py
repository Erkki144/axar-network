"""Admitted absence of labour is not inferred from missing records."""
from datetime import date
from typing import Literal
from pydantic import Field
from sqlalchemy import select
from . import people_admin as pa, services
from .models import PeopleZeroWorkReview as Review

class ZeroWorkIn(pa.Input):
    location_id:int
    business_date:date
    status:Literal["declared","withdrawn"]
    expected_revision:pa.Rev=0
    no_allocated_labour:bool=False
    reason:str=Field(min_length=3,max_length=300)

def reviews(s,tenant,day):
    q=select(Review).where(Review.tenant_id==tenant,Review.business_date==day)
    result={}
    for r in s.scalars(q.order_by(Review.revision.desc())):result.setdefault(r.location_id,r)
    return result

def out(r):
    return {"id":r.id,"location_id":r.location_id,"business_date":r.business_date.isoformat(),
            "revision":r.revision,"status":r.status,"no_allocated_labour":r.no_allocated_labour,"reason":r.reason,"created_at":r.created_at.isoformat()}

def save(s,tenant,body,actor,now,settings):
    pa._location(s,tenant,body.location_id,lock=True)
    old=pa._replay(s,tenant,Review,body)
    if old is not None:return old
    if body.business_date>services.business_date_for(now,settings):
        pa._bad("future day is not actual attendance evidence")
    prev=reviews(s,tenant,body.business_date).get(body.location_id)
    if body.expected_revision!=(prev.revision if prev else 0):
        raise services.Conflict("zero-work review changed; refresh")
    if len(body.reason.strip())<3:pa._bad("reason required for zero-work review")
    if body.status=="withdrawn" and (prev is None or prev.status!="declared"):
        raise services.Conflict("there is no active zero-work declaration")
    if body.status=="declared":
        if not body.no_allocated_labour:
            pa._bad("no attendance does not prove zero allocated labour cost")
        start,end=pa.business_window(body.business_date,settings)
        from .people_punch_review import pending_by_location
        if pending_by_location(s,tenant,start,end).get(body.location_id):
            raise services.Conflict("unreviewed clock evidence prevents zero-work declaration")
        if any(r.location_id==body.location_id and r.status!="cancelled" and r.starts_at<end and
               (r.ends_at is None or r.ends_at>start) for r in pa.latest_work(s,tenant,kind="attendance")):
            raise services.Conflict("actual attendance exists; cannot declare no work")
    row=Review(id=pa._uuid(),tenant_id=tenant,location_id=body.location_id,business_date=body.business_date,
        revision=prev.revision+1 if prev else 1,status=body.status,no_allocated_labour=body.status=="declared" and body.no_allocated_labour,reason=body.reason.strip(),
        request_key=body.request_key,request_hash=pa._hash(body),created_by=actor,created_at=now)
    s.add(row);s.flush();return row
