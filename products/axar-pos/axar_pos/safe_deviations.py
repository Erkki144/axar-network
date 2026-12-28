"""Append-only correction and independently verified recheck of a failed SAFE reading.

Closure documents a human review of this deviation only; it is not automatic
release of any food, equipment, inventory or legal authority decision.
"""
from typing import Annotated,Literal
import json
from pydantic import Field
from sqlalchemy import select,func
from . import auth,services,people_admin as pa,safe_documents as sd,safe_registers as sr
from .models import SafeObservation,SafePublication,SafeDeviationEvent,Location

class ActionIn(pa.Input):
    expected_sequence: Annotated[int,Field(strict=True,ge=0)]
    kind: Literal["action","recheck","verify"]
    note: Annotated[str,Field(max_length=1000)]=""
    containment: Literal["isolated","service_stopped","process_adjusted","other"]|None=None
    temperature_tenths: sr.Tenths|None=None
    check_value: Annotated[bool,Field(strict=True)]|None=None

def _events(s,tenant,observation_id):
    return list(s.scalars(select(SafeDeviationEvent).where(SafeDeviationEvent.tenant_id==tenant,
        SafeDeviationEvent.observation_id==observation_id).order_by(SafeDeviationEvent.sequence)))

def _event_out(r,box):
    raw=sd.opened(box,r,"deviation",r.payload_enc)
    if sd.digest(raw.encode())!=r.payload_hash:raise services.Conflict("SAFE correction integrity cannot be verified")
    return {"id":r.id,"sequence":r.sequence,"kind":r.kind,"outcome":r.outcome,
            "created_at":r.created_at.isoformat(),"created_by":r.created_by,**json.loads(raw)}

def state(last):
    if last is None:return "action_required"
    if last.kind=="action":return "recheck_required"
    if last.kind=="recheck":return "verify_required" if last.outcome=="pass" else "action_required"
    if last.kind=="verify":return "reviewed_closed"
    raise services.Conflict("unknown SAFE deviation evidence")

def state_map(s,tenant,ids):
    if not ids:return {}
    latest=select(SafeDeviationEvent.observation_id,func.max(SafeDeviationEvent.sequence).label("seq")).where(
        SafeDeviationEvent.tenant_id==tenant,SafeDeviationEvent.observation_id.in_(ids)).group_by(SafeDeviationEvent.observation_id).subquery()
    rows=s.scalars(select(SafeDeviationEvent).join(latest,(SafeDeviationEvent.observation_id==latest.c.observation_id)&
        (SafeDeviationEvent.sequence==latest.c.seq)).where(SafeDeviationEvent.tenant_id==tenant))
    found={r.observation_id:{"state":state(r),"sequence":r.sequence} for r in rows}
    return {i:found.get(i,{"state":"action_required","sequence":0}) for i in ids}

def _pair(s,who,observation_id,box,lock=False):
    sr._actor(who)
    o=s.scalar(select(SafeObservation).where(SafeObservation.tenant_id==who.tenant_id,
        SafeObservation.id==observation_id,SafeObservation.outcome=="deviation"))
    if not o:raise services.NotFound("SAFE deviation not found")
    p=s.scalar(select(SafePublication).where(SafePublication.tenant_id==who.tenant_id,SafePublication.id==o.publication_id))
    if p is None:raise services.Conflict("SAFE deviation publication is missing")
    if lock:sr._lock_location(s,who.tenant_id,p.location_id)
    rule=sr._payload(p,box)["rules"][o.field_index]
    if not sr._allowed(s,who,p,rule):raise services.Forbidden("SAFE deviation is not assigned")
    if lock and not sr._owner(who):sr._eligible(s,who.tenant_id,who.staff_id,p.location_id,lock=True)
    return o,p,rule

def _out(s,who,o,p,rule,box):
    rows=_events(s,who.tenant_id,o.id);last=rows[-1] if rows else None
    original=sr._observation(o,box)
    if not sr._owner(who) and o.recorded_by!=who.staff_id:
        original={k:v for k,v in original.items() if k not in ("note","recorded_by")}
    loc=s.scalar(select(Location.name).where(Location.tenant_id==p.tenant_id,Location.id==p.location_id))
    can_verify=sr._owner(who) and state(last)=="verify_required" and len(rows)>=2 and who.staff_id not in {rows[-1].created_by,rows[-2].created_by}
    events=[]
    for row in rows:
        item=_event_out(row,box)
        if not sr._owner(who) and row.created_by!=who.staff_id:item.pop("created_by",None)
        events.append(item)
    return {"observation_id":o.id,"location_id":p.location_id,"location_name":loc,
            "business_day":o.business_day.isoformat(),"title":sr._payload(p,box)["title"],
            "field":{k:v for k,v in rule.items() if k!="source_line"},
            "original":original,"state":state(last),"sequence":last.sequence if last else 0,
            "can_verify":can_verify,"events":events}

def listing(s,who,box,location=None):
    sr._actor(who)
    # Include open deviations across day/version changes, not just today's form.
    # Bounded page: flag truncation, never claim complete if more than 200.
    latest=select(SafeDeviationEvent.observation_id,func.max(SafeDeviationEvent.sequence).label("seq")).where(
        SafeDeviationEvent.tenant_id==who.tenant_id).group_by(SafeDeviationEvent.observation_id).subquery()
    closed=select(SafeDeviationEvent.observation_id).join(latest,
        (SafeDeviationEvent.observation_id==latest.c.observation_id)&(SafeDeviationEvent.sequence==latest.c.seq)).where(
        SafeDeviationEvent.tenant_id==who.tenant_id,SafeDeviationEvent.kind=="verify")
    q=select(SafeObservation,SafePublication).join(SafePublication,
         (SafePublication.tenant_id==SafeObservation.tenant_id)&(SafePublication.id==SafeObservation.publication_id)).where(
         SafeObservation.tenant_id==who.tenant_id,SafeObservation.outcome=="deviation",~SafeObservation.id.in_(closed))
    if location is not None:q=q.where(SafePublication.location_id==location)
    found=[]
    # Only the owner's actual tenant or assigned employee's allowed records are returned.
    # Scan up to 1000 in this initial bounded queue; truncation must be visible.
    rows=s.execute(q.order_by(SafeObservation.business_day,SafeObservation.id).limit(1001)).all()
    for o,p in rows[:1000]:
        rule=sr._payload(p,box)["rules"][o.field_index]
        if sr._allowed(s,who,p,rule):
            found.append(_out(s,who,o,p,rule,box))
            if len(found)>200:break
    return {"rows":found[:200],"truncated":len(rows)>1000 or len(found)>200}

def detail(s,who,observation_id,box):
    o,p,rule=_pair(s,who,observation_id,box)
    return _out(s,who,o,p,rule,box)

def append(s,who,observation_id,body,box,settings):
    o,p,rule=_pair(s,who,observation_id,box,lock=True)
    req=sd.digest(sd.canonical({"observation_id":o.id,**body.model_dump(exclude={"request_key"})}).encode())
    prev=s.scalar(select(SafeDeviationEvent).where(SafeDeviationEvent.tenant_id==who.tenant_id,
        SafeDeviationEvent.request_key==body.request_key))
    if prev:
        if prev.request_hash!=req or prev.created_by!=who.staff_id:raise services.Conflict("SAFE correction request already used")
        return _out(s,who,o,p,rule,box)
    rows=_events(s,who.tenant_id,o.id);last=rows[-1] if rows else None
    seq=last.sequence if last else 0;current=state(last)
    if body.expected_sequence!=seq:raise services.Conflict("SAFE deviation changed; refresh")
    if body.kind=="action":
        if current!="action_required":raise services.Conflict("corrective action is not the next step")
        if not body.containment or not body.note.strip() or body.temperature_tenths is not None or body.check_value is not None:
            raise sd.InvalidSource("record actual containment or corrective action with explanation")
        payload={"containment":body.containment,"note":body.note.strip()};outcome="recorded"
    elif body.kind=="recheck":
        if current!="recheck_required":raise services.Conflict("record corrective action before remeasurement")
        if body.containment is not None:raise sd.InvalidSource("remeasurement is not a containment decision")
        if rule["kind"]=="temperature" and body.temperature_tenths is not None and body.check_value is None:
            value=body.temperature_tenths
            passed=(rule["min_tenths"] is None or value>=rule["min_tenths"]) and (rule["max_tenths"] is None or value<=rule["max_tenths"])
        elif rule["kind"]=="check" and body.check_value is not None and body.temperature_tenths is None:
            value=body.check_value;passed=value==rule["expected_check"]
        else:raise sd.InvalidSource("remeasurement needs the original typed field")
        payload={"value":value,"measurement_kind":rule["kind"],"unit":rule["unit"],"note":body.note.strip()};outcome="pass" if passed else "deviation"
    else:
        if not sr._owner(who):raise services.Forbidden("independent owner review required")
        if current!="verify_required":raise services.Conflict("a passing recheck is required before independent verification")
        if len(rows)<2 or who.staff_id in {rows[-1].created_by,rows[-2].created_by}:
            raise services.Forbidden("another person must verify the latest action and recheck")
        if not body.note.strip() or body.containment is not None or body.temperature_tenths is not None or body.check_value is not None:
            raise sd.InvalidSource("record the independent verification explanation")
        payload={"note":body.note.strip(),"action_id":rows[-2].id,"recheck_id":last.id,
                 "food_release":"not_automatically_authorized"};outcome="verified"
    raw=sd.canonical(payload);now=settings.clock()
    event=SafeDeviationEvent(id=pa._uuid(),tenant_id=who.tenant_id,observation_id=o.id,
        sequence=seq+1,kind=body.kind,outcome=outcome,payload_hash=sd.digest(raw.encode()),
        request_key=body.request_key,request_hash=req,created_by=who.staff_id,created_at=now)
    event.payload_enc=box.seal(raw,sd.aad(event,"deviation"));s.add(event);s.flush()
    auth.audit(s,now,"safe.deviation."+body.kind,"ok",tenant_id=o.tenant_id,staff_id=who.staff_id,
        session_id=who.session_id,detail=f"observation={o.id};sequence={seq+1};outcome={outcome}")
    return _out(s,who,o,p,rule,box)
