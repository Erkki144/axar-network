"""Reusable, explicitly applied permission templates; never live role assignments."""
import json,unicodedata
from typing import Annotated
from pydantic import BaseModel,ConfigDict,Field,StrictBool
from sqlalchemy import select
from . import people_access as access,people_admin as pa,auth,services
from .models import PeopleAccessTemplate as Head,PeopleAccessTemplateRevision as Revision

class Values(BaseModel):
    model_config=ConfigDict(extra="forbid")
    team_view: access.Mode="inherit"
    plan_draft: access.Mode="inherit"
    plan_publish: access.Mode="inherit"
    attendance_review: access.Mode="inherit"
    attendance_approve: access.Mode="inherit"

class TemplateIn(pa.Input):
    template_id: Annotated[str,Field(min_length=1,max_length=36)] | None=None
    expected_revision: pa.Rev=0
    name: Annotated[str,Field(min_length=1,max_length=100)]
    values: Values
    active: StrictBool=True

def _out(r):
    return {"id":r.template_id,"revision":r.revision,"name":r.name,"active":r.active,
            "values":json.loads(r.values_json),"created_by":r.created_by,"created_at":r.created_at.isoformat()}

def listing(s,who):
    access._owner(who)
    q=select(Revision).join(Head,(Revision.template_id==Head.id)&(Revision.tenant_id==Head.tenant_id)&
                            (Revision.revision==Head.revision)).where(Head.tenant_id==who.tenant_id)
    return [_out(r) for r in s.scalars(q.order_by(Head.name_key,Head.id))]

def history(s,who,template):
    access._owner(who)
    rows=list(s.scalars(select(Revision).where(Revision.tenant_id==who.tenant_id,Revision.template_id==template)
                                  .order_by(Revision.revision.desc()).limit(50)))
    if not rows:raise services.NotFound("access template not found")
    return [_out(r) for r in rows]

def save(s,who,body,now):
    access._owner(who)
    auth._lock_managed(s,who,who.staff_id)
    prev=pa._replay(s,who.tenant_id,Revision,body)
    if prev:
        h=s.scalar(select(Head).where(Head.tenant_id==who.tenant_id,Head.id==prev.template_id))
        if prev.created_by!=who.staff_id or h is None or h.revision!=prev.revision:
            raise services.Conflict("template changed; refresh")
        return _out(prev)
    name=" ".join(body.name.split())
    nk=unicodedata.normalize("NFKC",name).casefold()
    if not name or not name.isprintable() or len(nk)>200:raise services.DomainError("readable template name required")
    values=body.values.model_dump()
    if values["team_view"]=="deny" and any(values[k]=="allow" for k in access.CAPABILITIES if k!="team_view"):
        raise services.DomainError("operational permissions require team view")
    if values["plan_publish"]=="allow" and values["plan_draft"]!="allow":
        raise services.DomainError("publication requires explicit planning permission")
    if body.template_id is None:
        if body.expected_revision!=0 or not body.active:raise services.DomainError("new template must be active")
        h=Head(id=pa._uuid(),tenant_id=who.tenant_id,name=name,name_key=nk,revision=1,active=True)
        s.add(h);s.flush()
    else:
        h=s.scalar(select(Head).where(Head.tenant_id==who.tenant_id,Head.id==body.template_id)
                    .with_for_update().execution_options(populate_existing=True))
        if h is None:raise services.NotFound("access template not found")
        if h.revision!=body.expected_revision:raise services.Conflict("template changed; refresh")
        h.name=name;h.name_key=nk;h.active=body.active;h.revision+=1;s.flush()
    r=Revision(id=pa._uuid(),tenant_id=who.tenant_id,template_id=h.id,revision=h.revision,name=name,active=h.active,
        values_json=json.dumps(values,sort_keys=True,separators=(",",":")),request_key=body.request_key,
        request_hash=pa._hash(body),created_by=who.staff_id,created_at=now)
    s.add(r);s.flush()
    auth.audit(s,now,"people.access.template","ok",tenant_id=who.tenant_id,staff_id=who.staff_id,
               session_id=who.session_id,detail=json.dumps({"template":h.id,"revision":r.revision}))
    return _out(r)
