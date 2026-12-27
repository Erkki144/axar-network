"""Cent-exact shared operating costs; payment due is not expense accrual."""
from __future__ import annotations
from datetime import date
import calendar
from collections.abc import Mapping
from .people_costing import allocate_cents, monthly_daily_amount, integer

UNALLOCATED="unallocated"

def payment_schedule(total_cents:int, weights:Mapping[int,int])->dict[int,int]:
    """Allocate amount due over 12 months. A payment calendar has no GL effect."""
    if set(weights)!=set(range(1,13)):
        raise ValueError("payment calendar requires all twelve months")
    # String keys give stable tie breaking across runtimes and integer IDs.
    return {int(k):v for k,v in allocate_cents(total_cents,{f"{k:02}":v for k,v in weights.items()}).items()}


def month_matrix(total_cents:int, month:date, weights:Mapping[str,int])->dict[date,dict[str,int]]:
    """One exact month × cost-center matrix, independent of report filtering.
    
    Each location's column total equals its approved share; each day's row
    equals its calendar-day accrual; remainder stays explicitly unallocated.
    Allocate daily totals against remaining quotas to preserve both margins.
    Signed adjustments are represented by sign reversal of the positive matrix.
    """
    if type(total_cents) is not int or month.day!=1:
        raise ValueError("integer cents and first day of accrual month required")
    if UNALLOCATED in weights:
        raise ValueError("unallocated is reserved")
    for v in weights.values():integer(v,"allocation basis points")
    used=sum(weights.values())
    if used>10000:raise ValueError("allocation weights exceed 100%")
    complete={**weights,UNALLOCATED:10000-used}
    remaining=allocate_cents(abs(total_cents),complete)
    sign=-1 if total_cents<0 else 1
    result={}
    for d in range(1,calendar.monthrange(month.year,month.month)[1]+1):
        day=month.replace(day=d)
        daily=monthly_daily_amount(abs(total_cents),day)
        row=allocate_cents(daily,remaining)
        for key,value in row.items():
            remaining[key]-=value
            if remaining[key]<0:raise AssertionError("allocation exceeds period quota")
        result[day]={key:sign*value for key,value in row.items()}
    if any(remaining.values()):raise AssertionError("unallocated period cents")
    return result

# Owner-only persistence and read model. Finance source refs are per charge line,
# never a real payment, bank connection or automatic accounting posting.
from typing import Annotated,Literal
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import select
from .models import PeopleSharedCostRevision as Cost, PeopleSharedCostWeight as Weight
from . import people_admin as pa, services

class Allocation(BaseModel):
    model_config=ConfigDict(extra="forbid")
    location_id:int
    weight_bp:Annotated[int,Field(strict=True,ge=1,le=10000)]

class SharedIn(pa.Input):
    pool_key:Annotated[str,Field(min_length=1,max_length=64)]
    name:Annotated[str,Field(min_length=1,max_length=100)]
    period_start:date
    category:Literal["rent","other"]
    expected_revision:pa.Rev=0
    accrual_cents:Annotated[int,Field(strict=True,ge=-100_000_000,le=100_000_000)]
    payment_due_cents:Annotated[int,Field(strict=True,ge=-100_000_000,le=100_000_000)]|None=None
    status:Literal["estimated","confirmed"]
    source_ref:Annotated[str|None,Field(max_length=150)]=None
    note:Annotated[str,Field(max_length=300)]=""
    weights:list[Allocation]=Field(max_length=200)

def latest(s,tenant,period):
    q=select(Cost).where(Cost.tenant_id==tenant,Cost.period_start==period)
    rows={}
    for r in s.scalars(q.order_by(Cost.pool_key,Cost.revision.desc())):rows.setdefault(r.pool_key,r)
    return rows

def weights_of(s,tenant,r):
    return {str(w.location_id):w.weight_bp for w in s.scalars(select(Weight).where(
        Weight.tenant_id==tenant,Weight.revision_id==r.id))}

def out(s,tenant,r):
    weights=weights_of(s,tenant,r);matrix=month_matrix(r.accrual_cents,r.period_start,weights)
    totals={k:sum(day[k] for day in matrix.values()) for k in next(iter(matrix.values()))}
    return {"id":r.id,"pool_key":r.pool_key,"name":r.name,"period_start":r.period_start.isoformat(),
        "category":r.category,"revision":r.revision,"accrual_cents":r.accrual_cents,
        "payment_due_cents":r.payment_due_cents,"status":r.status,"source_ref":r.source_ref,"note":r.note,
        "weights":weights,"allocated_cents":totals}

def save(s,tenant,body,actor,now):
    old=pa._replay(s,tenant,Cost,body)
    if old is not None:return old
    key=body.pool_key.strip().casefold();name=body.name.strip()
    if not key or len(key)>64 or not name or body.period_start.day!=1:pa._bad("cost pool needs key, name and first day of month")
    source=(body.source_ref or "").strip().casefold() or None
    if body.status=="estimated" and source:pa._bad("estimate uses a note; actual document reference is reserved for confirmation")
    if body.status=="confirmed" and not source:pa._bad("confirmed shared cost needs unique document line reference")
    if body.status=="estimated" and body.accrual_cents<0:pa._bad("negative estimate is not an actual correction")
    prev=latest(s,tenant,body.period_start).get(key)
    if body.expected_revision!=(prev.revision if prev else 0):
        raise services.Conflict("shared cost changed; refresh")
    if prev and prev.status=="confirmed" and (body.status!="confirmed" or not body.note.strip()):
        raise services.Conflict("confirmed shared cost correction needs confirmed source and reason")
    if prev and prev.category!=body.category:raise services.Conflict("shared cost category cannot change; correct the original")
    if source and s.scalar(select(Cost.id).where(Cost.tenant_id==tenant,Cost.source_ref==source)):
        raise services.Conflict("shared cost source already recorded")
    weights={str(w.location_id):w.weight_bp for w in body.weights}
    if len(weights)!=len(body.weights):pa._bad("one weight per location")
    try:month_matrix(body.accrual_cents,body.period_start,weights)
    except ValueError as exc:pa._bad(str(exc))
    for w in body.weights:pa._location(s,tenant,w.location_id)
    row=Cost(id=pa._uuid(),tenant_id=tenant,pool_key=key,name=name,period_start=body.period_start,
        category=body.category,revision=prev.revision+1 if prev else 1,accrual_cents=body.accrual_cents,
        payment_due_cents=body.payment_due_cents,status=body.status,source_ref=source,note=body.note.strip(),
        request_key=body.request_key,request_hash=pa._hash(body),created_by=actor,created_at=now)
    s.add(row);s.flush()
    s.add_all([Weight(id=pa._uuid(),tenant_id=tenant,revision_id=row.id,location_id=w.location_id,weight_bp=w.weight_bp) for w in body.weights])
    s.flush();return row

def day_allocations(s,tenant,day):
    """Read the whole approved matrix BEFORE outlet filtering."""
    period=day.replace(day=1);places={};unallocated={"rent":0,"other":0};sources=[]
    for r in latest(s,tenant,period).values():
        weights=weights_of(s,tenant,r)
        row=month_matrix(r.accrual_cents,period,weights)[day]
        remainder=row.pop(UNALLOCATED);unallocated[r.category]+=remainder
        sources.append({"id":r.id,"pool_key":r.pool_key,"category":r.category,"unallocated_cents":remainder})
        for place,amount in row.items():
            value=places.setdefault((int(place),r.category),{"cents":0,"status":"confirmed","ids":[]})
            value["cents"]+=amount;value["ids"].append(r.id)
            if r.status=="estimated":value["status"]="estimated"
    return places,unallocated,sources


def incremental_contribution(net_incremental_sales_cents:int,incremental_goods_cents:int,
                             incremental_other_costs_cents:int)->int:
    """Decision-only counterfactual, supplied explicitly; never infer lost demand."""
    if any(type(x) is not int for x in (net_incremental_sales_cents,incremental_goods_cents,incremental_other_costs_cents)):
        raise ValueError("incremental values must be integer cents")
    return net_incremental_sales_cents-incremental_goods_cents-incremental_other_costs_cents
