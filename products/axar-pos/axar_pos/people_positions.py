"""Business position settings, not application roles or permissions."""
from __future__ import annotations
import unicodedata
from typing import Annotated
from .models import PeoplePlanningSettings as SettingsRow
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from . import people_admin as pa, services, auth
from .models import PeoplePosition as Job, PeoplePositionAlias as Alias, PeoplePositionLink as Link

class CreateIn(pa.Input):
    name:pa.Position

class ChangeIn(pa.BaseModel):
    model_config=pa.ConfigDict(extra="forbid")
    name:pa.Position
    active:bool
    expected_revision:pa.Rev

def key_for(name):
    name=unicodedata.normalize("NFC",name.strip())
    if not name or name=="*" or len(name)>100:raise services.DomainError("enter a valid job name")
    key=name.casefold()
    if len(key)>200:raise services.DomainError("job name is too long after normalization")
    return name,key

def find(s,tenant,name):
    _,key=key_for(name)
    return s.scalar(select(Job).join(Alias,(Alias.tenant_id==Job.tenant_id)&(Alias.position_id==Job.id))
                    .where(Job.tenant_id==tenant,Alias.name_key==key))

def by_id(s,tenant,ident,lock=False):
    q=select(Job).where(Job.tenant_id==tenant,Job.id==ident)
    row=s.scalar(q.with_for_update() if lock else q)
    if row is None:raise services.NotFound("job not found")
    return row

def _new(s,tenant,name,now,actor,request_key=None,request_hash=None):
    display,key=key_for(name)
    row=Job(id=pa._uuid(),tenant_id=tenant,name=display,active=True,revision=1,created_at=now,request_key=request_key or pa._uuid(),request_hash=request_hash or "auto")
    s.add(row);s.flush();s.add(Alias(id=pa._uuid(),tenant_id=tenant,position_id=row.id,name=display,name_key=key,created_at=now))
    auth.audit(s,now,"people.position_create","ok",tenant_id=tenant,staff_id=actor,detail=f"position={row.id}")
    s.flush();return row

def create(s,tenant,body,now,actor):
    replay=pa._replay(s,tenant,Job,body)
    if replay is not None:return replay
    if find(s,tenant,body.name):raise services.Conflict("job name already belongs to a position")
    return _new(s,tenant,body.name,now,actor,body.request_key,pa._hash(body))

def resolve(s,tenant,name,ident,now,actor,allow_inactive=None,allow_create=False):
    if ident:
        row=by_id(s,tenant,ident)
        match=find(s,tenant,name)
        if match is None or match.id!=row.id:raise services.Conflict("job name and identity differ; refresh")
    else:
        row=find(s,tenant,name)
        if row is None:
            if not allow_create:raise services.Conflict("job not in registry; create it explicitly before assignment")
            row=_new(s,tenant,name,now,actor)
    if not row.active and row.id!=allow_inactive:raise services.Conflict("job is archived; choose an active job")
    return row

def change(s,tenant,ident,body,now,actor):
    row=by_id(s,tenant,ident,lock=True)
    if row.revision!=body.expected_revision:raise services.Conflict("job changed; refresh")
    name,key=key_for(body.name)
    alias=s.scalar(select(Alias).where(Alias.tenant_id==tenant,Alias.name_key==key))
    if alias and alias.position_id!=row.id:raise services.Conflict("job name already belongs to another position")
    if not alias:s.add(Alias(id=pa._uuid(),tenant_id=tenant,position_id=row.id,name=name,name_key=key,created_at=now))
    old=row.name
    row.name,row.active,row.revision=name,body.active,row.revision+1
    auth.audit(s,now,"people.position_change","ok",tenant_id=tenant,staff_id=actor,detail=f"position={row.id} name={old!r}->{name!r} active={row.active}")
    s.flush();return row

def out(r):
    return {"id":r.id,"name":r.name,"active":r.active,"revision":r.revision}

def list_all(s,tenant):
    aliases={}
    for a in s.scalars(select(Alias).where(Alias.tenant_id==tenant).order_by(Alias.created_at,Alias.id)):
        aliases.setdefault(a.position_id,[]).append(a.name)
    return [{**out(r),"aliases":[n for n in aliases.get(r.id,[]) if n!=r.name]}
            for r in s.scalars(select(Job).where(Job.tenant_id==tenant).order_by(Job.name,Job.id))]

def link(s,tenant,staff,position_id,*,term_id=None,work_revision_id=None):
    s.add(Link(id=pa._uuid(),tenant_id=tenant,staff_id=staff,position_id=position_id,term_id=term_id,work_revision_id=work_revision_id))
    s.flush()

def linked_id(s,tenant,*,term_id=None,work_revision_id=None):
    q=select(Link.position_id).where(Link.tenant_id==tenant)
    q=q.where(Link.term_id==term_id) if term_id is not None else q.where(Link.work_revision_id==work_revision_id)
    return s.scalar(q)


class PlanningIn(pa.BaseModel):
    model_config=pa.ConfigDict(extra="forbid")
    default_start_minutes: Annotated[int,Field(strict=True,ge=0,lt=1440)]
    default_duration_minutes: Annotated[int,Field(strict=True,ge=1,le=1440)]
    expected_revision:pa.Rev

def planning_out(row):
    return {"default_start_minutes":row.default_start_minutes if row else 540,
            "default_duration_minutes":row.default_duration_minutes if row else 480,
            "revision":row.revision if row else 0}

def planning(s,tenant):
    return planning_out(s.get(SettingsRow,tenant))

def save_planning(s,tenant,body,now,actor):
    row=s.scalar(select(SettingsRow).where(SettingsRow.tenant_id==tenant).with_for_update())
    if body.expected_revision!=(row.revision if row else 0):raise services.Conflict("planning defaults changed; refresh")
    if row is None:
        row=SettingsRow(tenant_id=tenant,revision=0)
        s.add(row)
    old=planning_out(row) if row.revision else planning_out(None)
    row.default_start_minutes=body.default_start_minutes
    row.default_duration_minutes=body.default_duration_minutes
    row.revision+=1;row.updated_at=now;row.updated_by=actor
    auth.audit(s,now,"people.planning_settings","ok",tenant_id=tenant,staff_id=actor,detail=f"before={old} after={planning_out(row)}")
    s.flush();return row


def linked_ids(s,tenant,ids,*,kind):
    """Batch read only the already-scoped record IDs, never N+1 per roster cell."""
    column=Link.term_id if kind=="term" else Link.work_revision_id
    result={}
    ids=list(ids)
    for i in range(0,len(ids),500):
        result.update(dict(s.execute(select(column,Link.position_id).where(
            Link.tenant_id==tenant,column.in_(ids[i:i+500]))).all()))
    return result
