"""Publish exact reviewed SAFE forms, then record actual daily observations.

Initial scope: owner publishes, explicitly assigned active worker or owner records
one online observation per configured field/business day. No automated authority
approval, no offline data, no stock disposition, no silent correction.
"""
from datetime import date, datetime, timedelta, time
from zoneinfo import ZoneInfo
from typing import Annotated
import json
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from . import auth, services, people_admin as pa, safe_documents as sd
from .models import Location, SafeDocument, SafeFormRevision, SafePublication, SafeObservation, Staff

Id=sd.Id
Tenths=Annotated[int,Field(strict=True,ge=-1000,le=3000)]
Index=Annotated[int,Field(strict=True,ge=0,lt=200)]
Hash=Annotated[str,Field(pattern=r"^[a-f0-9]{64}$")]

class FieldRule(BaseModel):
    model_config=ConfigDict(extra="forbid")
    field_index: Index
    assigned_staff_id: Id
    due_minute: Annotated[int,Field(strict=True,ge=0,lt=1440)]
    min_tenths: Tenths|None=None
    max_tenths: Tenths|None=None
    expected_check: Annotated[bool,Field(strict=True)]|None=None

class PublishIn(pa.Input):
    document_id: Id
    expected_revision: Annotated[int,Field(strict=True,ge=1)]
    expected_hash: Hash
    effective_day: date
    acknowledged: Annotated[bool,Field(strict=True)]
    review_note: Annotated[str,Field(min_length=1,max_length=500)]
    rules: Annotated[list[FieldRule],Field(min_length=1,max_length=200)]

class ObservationIn(pa.Input):
    publication_id: Id
    expected_hash: Hash
    expected_business_day: date
    field_index: Index
    temperature_tenths: Tenths|None=None
    check_value: Annotated[bool,Field(strict=True)]|None=None
    text_value: Annotated[str,Field(max_length=1000)]|None=None
    note: Annotated[str,Field(max_length=1000)]=""

def _owner(who):
    return not who.demo and who.kind=="admin" and who.mfa and "owner" in who.roles

def _actor(who):
    if not (_owner(who) or (not who.demo and who.kind=="people" and who.mfa)):
        raise services.Forbidden("SAFE observation requires private employee or owner authentication")

def _eligible(s,tenant,staff_id,location,lock=False):
    st=pa._staff(s,tenant,staff_id,active=False,lock=lock)
    if not st.active or not any(r.role!="ended" and r.location_id in (None,location) for r in st.roles):
        raise services.Forbidden("employee is not currently assigned to this location")
    return st

def _lock_location(s,tenant,location):
    row=s.scalar(select(Location.id).where(Location.tenant_id==tenant,Location.id==location).with_for_update())
    if row is None:raise services.NotFound("SAFE location not found")
    return row

def _payload(p,box):
    raw=sd.opened(box,p,"publication",p.payload_enc)
    if sd.digest(raw.encode())!=p.payload_hash:raise services.Conflict("SAFE publication integrity could not be verified")
    return json.loads(raw)

def _metadata(p,box,private=True):
    data=_payload(p,box)
    result={"id":p.id,"document_id":p.document_id,"location_id":p.location_id,
            "source_revision":p.source_revision,"effective_day":p.effective_day.isoformat(),
            "hash":p.payload_hash,"created_at":p.created_at.isoformat(),
            "authority_status":"recorded_not_verified","title":data["title"]}
    if private:result.update({"rules":data["rules"],"source_sha256":data["source_sha256"],"review_note":data["review_note"]})
    if private and "source_page_scope" in data:result["source_page_scope"]=data["source_page_scope"]
    return result

def publish(s,who,body,box,settings):
    sd.require_owner(who)
    d=sd.doc(s,who,body.document_id)
    _lock_location(s,who.tenant_id,d.location_id)
    req=pa._hash(body)
    prior=s.scalar(select(SafePublication).where(SafePublication.tenant_id==who.tenant_id,SafePublication.request_key==body.request_key))
    if prior:
        if prior.request_hash!=req:raise services.Conflict("SAFE publication request already used")
        return _metadata(prior,box)
    now=settings.clock(); today=services.business_date_for(now,settings)
    if not body.acknowledged or not body.review_note.strip():raise sd.InvalidSource("explicit plan review is required")
    if body.effective_day<today:raise sd.InvalidSource("SAFE publication cannot be backdated")
    current=sd.current(s,d);draft=sd.revision_out(current,box)
    if current.revision!=body.expected_revision or current.payload_hash!=body.expected_hash:
        raise services.Conflict("SAFE draft changed; review the exact current version")
    if draft["generation_status"]!="user_reviewed_draft" or not draft["fields"]:
        raise sd.InvalidSource("review and save form fields before publication")
    if s.scalar(select(SafePublication.id).where(SafePublication.tenant_id==d.tenant_id,
         SafePublication.document_id==d.id,SafePublication.effective_day==body.effective_day)):
        raise services.Conflict("a publication already exists for that document and business day; use a new effective day")
    # The location lock also serializes actual recording. A new version must
    # never replace a day that already contains evidence from this document.
    if s.scalar(select(SafeObservation.id).join(SafePublication,
         (SafePublication.id==SafeObservation.publication_id) &
         (SafePublication.tenant_id==SafeObservation.tenant_id)).where(
         SafeObservation.tenant_id==d.tenant_id,SafePublication.document_id==d.id,
         SafeObservation.business_day==body.effective_day).limit(1)) is not None:
        raise services.Conflict("this business day already has SAFE observations; choose a later effective day")
    rules={r.field_index:r for r in body.rules}
    if len(rules)!=len(body.rules) or set(rules)!=set(range(len(draft["fields"]))):
        raise sd.InvalidSource("every reviewed draft field requires one explicit daily rule")
    reviewed=[]
    for idx,field in enumerate(draft["fields"]):
        rule=rules[idx]
        assignee=_eligible(s,d.tenant_id,rule.assigned_staff_id,d.location_id)
        roles={r.role for r in assignee.roles}
        if roles & set(auth.MANAGER_ROLES) and "owner" not in roles:
            raise sd.InvalidSource("manager SAFE recording is not enabled in this slice; assign an employee or owner")
        if field["frequency"].strip().casefold() not in ("iga päev","igapäevane","daily") or not field["limit_text"].strip():
            raise sd.InvalidSource("this slice requires explicit daily frequency (iga päev) and procedure or limit description")
        if field["kind"]=="temperature":
            if rule.expected_check is not None or (rule.min_tenths is None and rule.max_tenths is None):
                raise sd.InvalidSource("temperature field needs an explicit numeric limit")
            if rule.min_tenths is not None and rule.max_tenths is not None and rule.min_tenths>rule.max_tenths:
                raise sd.InvalidSource("temperature range is reversed")
        elif field["kind"]=="check":
            if rule.expected_check is None or rule.min_tenths is not None or rule.max_tenths is not None:
                raise sd.InvalidSource("check requires explicit expected answer")
        elif any(x is not None for x in (rule.min_tenths,rule.max_tenths,rule.expected_check)):
            raise sd.InvalidSource("text fields cannot have numeric or boolean pass limits")
        # No guessing of legal thresholds. Human-reviewed values configure one daily observation.
        reviewed.append({**field,**rule.model_dump(),"schedule_kind":"daily"})
    payload={"title":sd.metadata(d,box)["title"],"source_sha256":d.sha256,"source_hash":current.payload_hash,
             "review_note":body.review_note.strip(),"rules":reviewed}
    if "page_scope" in draft:
        scope=draft["page_scope"]
        if scope["review_status"]!="owner_reviewed_scope_not_authority_verified":
            raise sd.InvalidSource("explicit PDF source scope review is required")
        payload["source_page_scope"]=scope
    raw=sd.canonical(payload)
    p=SafePublication(id=pa._uuid(),tenant_id=d.tenant_id,location_id=d.location_id,document_id=d.id,
        source_revision=current.revision,effective_day=body.effective_day,payload_hash=sd.digest(raw.encode()),
        request_key=body.request_key,request_hash=req,created_by=who.staff_id,created_at=now)
    p.payload_enc=box.seal(raw,sd.aad(p,"publication"))
    s.add(p);s.flush()
    auth.audit(s,now,"safe.plan_published","ok",tenant_id=p.tenant_id,staff_id=who.staff_id,
        session_id=who.session_id,detail=f"plan={p.id};document={d.id}")
    return _metadata(p,box)

def _active(s,who,day,location=None):
    q=select(SafePublication).where(SafePublication.tenant_id==who.tenant_id,SafePublication.effective_day<=day)
    if location is not None:q=q.where(SafePublication.location_id==location)
    rows=s.scalars(q.order_by(SafePublication.effective_day.desc(),SafePublication.id)).all()
    active={}
    for p in rows:active.setdefault(p.document_id,p)
    return list(active.values())

def _allowed(s,who,p,rule):
    if _owner(who):return True
    if rule["assigned_staff_id"]!=who.staff_id:return False
    try:_eligible(s,who.tenant_id,who.staff_id,p.location_id)
    except (services.Forbidden,services.NotFound):return False
    return True

def _observation(r,box):
    raw=sd.opened(box,r,"observation",r.value_enc)
    if sd.digest(raw.encode())!=r.value_hash:raise services.Conflict("SAFE observation integrity could not be verified")
    return {"id":r.id,"observed_at":r.observed_at.isoformat(),"outcome":r.outcome,
            "recorded_by":r.recorded_by,**json.loads(raw)}

def _state(p,rule,day,now,settings):
    today=services.business_date_for(now,settings)
    if day<today:return "missing"
    if day>today:return "scheduled"
    # Deadline measured in minutes from the configured local business-day start.
    local=now.astimezone(ZoneInfo(settings.business_timezone))
    start=datetime.combine(day,time(settings.business_day_cutoff_hour),tzinfo=ZoneInfo(settings.business_timezone))
    due=start+timedelta(minutes=rule["due_minute"])
    return "overdue" if local>=due else "pending"

def daily(s,who,box,settings,day=None,location=None):
    _actor(who)
    now=settings.clock();today=services.business_date_for(now,settings)
    if not _owner(who) and (day is not None and day!=today):
        raise services.Forbidden("employee sees only current assigned register")
    day=day or today
    active=_active(s,who,day,location)
    ids=[p.id for p in active]
    observations={(o.publication_id,o.field_index):o for o in s.scalars(select(SafeObservation).where(
        SafeObservation.tenant_id==who.tenant_id,SafeObservation.business_day==day,SafeObservation.publication_id.in_(ids)))} if ids else {}
    from . import safe_deviations
    deviations=safe_deviations.state_map(s,who.tenant_id,[o.id for o in observations.values() if o.outcome=="deviation"])
    result=[]
    for p in active:
        data=_payload(p,box);fields=[]
        for rule in data["rules"]:
            if not _allowed(s,who,p,rule):continue
            observation=observations.get((p.id,rule["field_index"]))
            # A worker never learns someone else's entry value; own assigned field shows its recorded outcome,
            # but private notes not written by this worker remain supervisor-only.
            out=None
            if observation:
                if _owner(who) or observation.recorded_by==who.staff_id:out=_observation(observation,box)
                else:out={"outcome":observation.outcome,"observed_at":observation.observed_at.isoformat()}
            f={k:v for k,v in rule.items() if k not in ("source_line",)}
            if _owner(who) and "source_page_scope" in data:
                anchor=next((a for a in data["source_page_scope"]["anchors"] if a["source_line"]==rule["source_line"]),None)
                if anchor is not None:f["source_anchor"]={**anchor,"source_revision":p.source_revision}
            fields.append({**f,"state":observation.outcome if observation else _state(p,rule,day,now,settings),
                           "observation":out,"deviation":deviations.get(observation.id) if observation else None})
        if fields:
            name=s.scalar(select(Location.name).where(Location.tenant_id==who.tenant_id,Location.id==p.location_id))
            result.append({**_metadata(p,box,private=False),"location_name":name,"fields":fields})
    return {"business_day":day.isoformat(),"cutoff_hour":settings.business_day_cutoff_hour,"timezone":settings.business_timezone,"plans":result}

def record(s,who,body,box,settings):
    _actor(who)
    p=s.scalar(select(SafePublication).where(SafePublication.tenant_id==who.tenant_id,SafePublication.id==body.publication_id))
    if not p:raise services.NotFound("SAFE publication not found")
    _lock_location(s,p.tenant_id,p.location_id)
    now=settings.clock();day=services.business_date_for(now,settings)
    data=_payload(p,box)
    if body.field_index>=len(data["rules"]):raise services.NotFound("SAFE field not found")
    rule=data["rules"][body.field_index]
    if not _allowed(s,who,p,rule):raise services.Forbidden("SAFE field is not assigned")
    if not _owner(who):_eligible(s,p.tenant_id,who.staff_id,p.location_id,lock=True)
    if body.expected_hash!=p.payload_hash:raise services.Conflict("SAFE plan changed; review current version")
    req=pa._hash(body)
    old=s.scalar(select(SafeObservation).where(SafeObservation.tenant_id==who.tenant_id,SafeObservation.request_key==body.request_key))
    if old:
        if old.request_hash!=req or old.recorded_by!=who.staff_id:raise services.Conflict("SAFE observation key already used")
        return _observation(old,box)
    if body.expected_business_day!=day:
        raise services.Conflict("SAFE business day changed; refresh without moving the measurement")
    if p.id not in {a.id for a in _active(s,who,day,p.location_id)}:
        raise services.Conflict("SAFE publication is not active for this business day")
    if s.scalar(select(SafeObservation.id).where(SafeObservation.tenant_id==who.tenant_id,
        SafeObservation.publication_id==p.id,SafeObservation.business_day==day,SafeObservation.field_index==body.field_index)):
        raise services.Conflict("observation already exists; preserve the original for correction or follow-up")
    if sum(x is not None for x in (body.temperature_tenths,body.check_value,body.text_value))!=1:
        raise sd.InvalidSource("record exactly one measured value of the configured type")
    if rule["kind"]=="temperature" and body.temperature_tenths is not None:
        value=body.temperature_tenths
        passed=(rule["min_tenths"] is None or value>=rule["min_tenths"]) and (rule["max_tenths"] is None or value<=rule["max_tenths"])
        outcome="pass" if passed else "deviation"
    elif rule["kind"]=="check" and body.check_value is not None:
        value=body.check_value;outcome="pass" if value==rule["expected_check"] else "deviation"
    elif rule["kind"]=="text" and body.text_value and body.text_value.strip():
        value=body.text_value.strip();outcome="recorded"
    else:raise sd.InvalidSource("measurement does not match configured field type")
    raw=sd.canonical({"value":value,"kind":rule["kind"],"unit":rule["unit"],"note":body.note.strip()})
    o=SafeObservation(id=pa._uuid(),tenant_id=p.tenant_id,publication_id=p.id,field_index=body.field_index,
        business_day=day,outcome=outcome,value_hash=sd.digest(raw.encode()),request_key=body.request_key,
        request_hash=req,recorded_by=who.staff_id,observed_at=now)
    o.value_enc=box.seal(raw,sd.aad(o,"observation"));s.add(o);s.flush()
    auth.audit(s,now,"safe.observation","ok",tenant_id=p.tenant_id,staff_id=who.staff_id,session_id=who.session_id,
               detail=f"observation={o.id};outcome={outcome}")
    return _observation(o,box)
