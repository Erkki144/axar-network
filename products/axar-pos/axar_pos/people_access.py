"""Scoped, owner-managed operational PEOPLE capabilities.

This policy does not grant an Office login, cash permission, payroll,
contracts, personnel administration, or a location outside the role scope.
Role/location is a ceiling; explicit denies and missing prerequisites win.
"""
from __future__ import annotations
import hashlib,json
from typing import Annotated,Literal
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import select
from . import auth,people_admin as pa,people_positions as jobs,services
from .models import Location,Staff,PeopleAccessRevision as Revision,PeopleWorkRevision,PeoplePosition,Register

Capability=Literal["team_view","plan_draft","plan_publish","attendance_review","attendance_approve"]
Mode=Literal["inherit","allow","deny"]
CAPABILITIES=("team_view","plan_draft","plan_publish","attendance_review","attendance_approve")
DEFAULT={"team_view":True,"plan_draft":False,"plan_publish":False,"attendance_review":False,"attendance_approve":False}

class Rule(BaseModel):
    model_config=ConfigDict(extra="forbid")
    location_id: Annotated[int,Field(strict=True,ge=1)]
    team_view: Mode="inherit"
    plan_draft: Mode="inherit"
    plan_publish: Mode="inherit"
    attendance_review: Mode="inherit"
    attendance_approve: Mode="inherit"

class PolicyIn(pa.Input):
    expected_revision: pa.Rev=0
    expected_staff_version: Annotated[str,Field(pattern=r"^[a-f0-9]{16}$")]
    rules:list[Rule]=Field(default_factory=list,max_length=500)
    note: Annotated[str,Field(min_length=3,max_length=300)]

def _owner(who):
    if who.demo or who.kind!="admin" or not who.mfa or "owner" not in who.roles:
        raise services.Forbidden("only the authenticated owner may configure PEOPLE access")

def _scope_hash(st):
    # Names and PINs have no effect on operational scope.
    return hashlib.sha256(json.dumps([st.active,sorted((r.role,r.location_id or 0) for r in st.roles)]).encode()).hexdigest()

def _latest(s,tenant,staff):
    return s.scalar(select(Revision).where(Revision.tenant_id==tenant,Revision.staff_id==staff)
                    .order_by(Revision.revision.desc()).limit(1))

def _locations(s,tenant):
    return {r.id:r.name for r in s.scalars(select(Location).where(Location.tenant_id==tenant))}

def _eligible(st,locations):
    if not st.active:return set()
    roles={r.role for r in st.roles}
    if "owner" in roles:return set(locations)
    allowed={r.location_id for r in st.roles if r.role=="manager"}
    return set(locations) if None in allowed else set(locations)&allowed

def _matrix(st,latest,locations):
    eligible=_eligible(st,locations)
    valid=latest is None or (not latest.invalidated and latest.scope_hash==_scope_hash(st))
    by={r["location_id"]:r for r in json.loads(latest.rules_json)} if latest and valid else {}
    owner=st.active and any(r.role=="owner" for r in st.roles)
    result=[]
    for loc in sorted(eligible):
        overrides=by.get(loc,{})
        modes={k:overrides.get(k,"inherit") for k in CAPABILITIES}
        effective={k:(True if owner else valid and (DEFAULT[k] if modes[k]=="inherit" else modes[k]=="allow")) for k in CAPABILITIES}
        effective["plan_draft"] &= effective["team_view"]
        effective["plan_publish"] &= effective["plan_draft"]
        effective["attendance_review"] &= effective["team_view"]
        effective["attendance_approve"] &= effective["team_view"]
        result.append({"location_id":loc,"name":locations[loc],"rules":modes,"effective":effective})
    return result, bool(latest and not valid)

def overview(s,who,staff_id):
    _owner(who)
    st=pa._staff(s,who.tenant_id,staff_id,active=False)
    latest=_latest(s,who.tenant_id,staff_id)
    locations=_locations(s,who.tenant_id)
    matrix,stale=_matrix(st,latest,locations)
    history=list(s.scalars(select(Revision).where(Revision.tenant_id==who.tenant_id,Revision.staff_id==staff_id)
                           .order_by(Revision.revision.desc()).limit(30)))
    actors=dict(s.execute(select(Staff.id,Staff.display_name).where(Staff.tenant_id==who.tenant_id,
                            Staff.id.in_({r.created_by for r in history}))).all())
    baseline=[]
    for loc,name in sorted(locations.items()):
        roles=auth.roles_at(st,loc) if st.active else frozenset()
        if roles:
            baseline.append({"location_id":loc,"name":name,"roles":sorted(roles),
                "role_gates":[k for k,allowed in auth.PERMISSIONS.items() if roles & set(allowed)]})
    return {"staff_id":st.id,"staff_version":auth.staff_version(st),"revision":latest.revision if latest else 0,
            "editable":st.active and any(r.role=="manager" for r in st.roles) and not any(r.role=="owner" for r in st.roles),
            "needs_review":stale,"locations":matrix,"role_baseline":baseline,
            "history":[{"revision":r.revision,"invalidated":r.invalidated,"rules":json.loads(r.rules_json),
                        "note":r.note,"created_at":r.created_at.isoformat(),"created_by":r.created_by,"actor_name":actors.get(r.created_by,"Tundmatu kasutaja")}
                       for r in history]}

def save(s,who,staff_id,body,now):
    _owner(who)
    st=auth._lock_managed(s,who,staff_id)
    # Owner privileges cannot be edited or weakened by this module.
    if not st.active or any(r.role=="owner" for r in st.roles) or not any(r.role=="manager" for r in st.roles):
        raise services.Forbidden("PEOPLE overrides require an active manager and cannot change the owner")
    current=_latest(s,who.tenant_id,staff_id)
    old=pa._replay(s,who.tenant_id,Revision,body)
    if old:
        if old.staff_id!=staff_id or old.created_by!=who.staff_id or not current or old.id!=current.id:
            raise services.Conflict("access decision changed; refresh")
        return overview(s,who,staff_id)
    if body.expected_staff_version!=auth.staff_version(st) or body.expected_revision!=(current.revision if current else 0):
        raise services.Conflict("staff or access settings changed; refresh")
    if len(body.note.strip())<3:raise services.DomainError("record the reason for the access change")
    eligible=_eligible(st,_locations(s,who.tenant_id)); ids=[r.location_id for r in body.rules]
    if len(ids)!=len(set(ids)) or not set(ids)<=eligible:
        raise services.DomainError("rules must identify unique locations already assigned to this manager")
    data=[r.model_dump() for r in sorted(body.rules,key=lambda r:r.location_id)]
    row=Revision(id=pa._uuid(),tenant_id=who.tenant_id,staff_id=staff_id,revision=(current.revision+1 if current else 1),
                 scope_hash=_scope_hash(st),rules_json=json.dumps(data,sort_keys=True,separators=(",",":")),
                 invalidated=False,note=body.note.strip(),request_key=body.request_key,request_hash=pa._hash(body),
                 created_by=who.staff_id,created_at=now)
    # Reject misleading choices rather than imply an independent write works without view/draft.
    for r in data:
        if r["team_view"]=="deny" and any(r[k]=="allow" for k in CAPABILITIES if k!="team_view"):
            raise services.DomainError("operational permissions require team view")
        if r["plan_publish"]=="allow" and r["plan_draft"]!="allow":
            raise services.DomainError("publication requires explicit planning permission")
    s.add(row);s.flush()
    auth.audit(s,now,"people.access.set","ok",tenant_id=who.tenant_id,staff_id=who.staff_id,
               session_id=who.session_id,detail=json.dumps({"target":staff_id,"revision":row.revision}))
    return overview(s,who,staff_id)

def invalidate(s,st,actor,now):
    """A role change/deactivation must not reactivate an old delegated grant."""
    prev=_latest(s,st.tenant_id,st.id)
    if prev is None or prev.invalidated:return
    r=Revision(id=pa._uuid(),tenant_id=st.tenant_id,staff_id=st.id,revision=prev.revision+1,
               scope_hash=_scope_hash(st),rules_json=prev.rules_json,invalidated=True,note="Employee role or status changed; review required",
               request_key="invalidate-"+pa._uuid(),request_hash=hashlib.sha256(prev.id.encode()).hexdigest(),
               created_by=actor,created_at=now)
    s.add(r);s.flush()
    auth.audit(s,now,"people.access.invalidate","ok",tenant_id=st.tenant_id,staff_id=actor,
               detail=json.dumps({"target":st.id,"revision":r.revision}))

def effective(s,who):
    if who.demo:return None
    if who.kind!="admin" or not who.mfa:raise services.Forbidden("Office authentication required")
    st=pa._staff(s,who.tenant_id,who.staff_id)
    if frozenset(r.role for r in st.roles)!=who.roles or frozenset(r.location_id for r in st.roles if r.role in auth.MANAGER_ROLES)!=who.location_ids:
        raise services.Forbidden("your rights just changed; refresh")
    matrix,_=_matrix(st,_latest(s,who.tenant_id,st.id),_locations(s,who.tenant_id))
    return {r["location_id"]:r["effective"] for r in matrix}

def team_scope(s,who):
    matrix=effective(s,who)
    if matrix is None or "owner" in who.roles:return None,matrix
    return {loc for loc,rights in matrix.items() if rights["team_view"]},matrix

def _require(s,who,location,capability):
    if who.demo:raise services.Forbidden("delegated planning requires central authentication")
    matrix=effective(s,who)
    if not matrix.get(location,{}).get(capability):raise services.Forbidden("PEOPLE action is not permitted at this location")

def _plan_out(s,r):
    return {"staff_id":r.staff_id,"series_id":r.series_id,"revision":r.revision,"location_id":r.location_id,
            "position":r.position,"position_id":jobs.linked_id(s,r.tenant_id,work_revision_id=r.id),
            "status":r.status,"starts_at":r.starts_at.isoformat(),"ends_at":r.ends_at.isoformat() if r.ends_at else None,
            "breaks":json.loads(r.unpaid_breaks_json)}

def _plan(s,tenant,series):
    return s.scalar(select(PeopleWorkRevision).where(PeopleWorkRevision.tenant_id==tenant,
                    PeopleWorkRevision.series_id==series,PeopleWorkRevision.kind=="plan")
                    .order_by(PeopleWorkRevision.revision.desc()).limit(1))

def read_plan(s,who,series):
    r=_plan(s,who.tenant_id,series)
    if r is None:raise services.NotFound("plan not found")
    _require(s,who,r.location_id,"plan_draft")
    return _plan_out(s,r)

def save_plan(s,who,body,now):
    if who.demo or who.kind!="admin" or not who.mfa:raise services.Forbidden("Office authentication required")
    if body.kind!="plan" or body.create_position or not body.position_id:
        raise services.DomainError("delegated planning uses existing business jobs and never changes attendance")
    from .models import Staff
    held={st.id:st for st in s.scalars(select(Staff).where(Staff.tenant_id==who.tenant_id,
            Staff.id.in_({who.staff_id,body.staff_id})).order_by(Staff.id).with_for_update().execution_options(populate_existing=True))}
    actor=held.get(who.staff_id); target=held.get(body.staff_id)
    if actor is None or not actor.active or target is None or not target.active:
        raise services.NotFound("employee not available")
    if any(r.role=="owner" for r in target.roles) and "owner" not in who.roles:
        raise services.Forbidden("owner schedule is not managed by a delegated manager")
    cap="plan_publish" if body.status in ("approved","cancelled") else "plan_draft"
    _require(s,who,body.location_id,cap)
    prev=_plan(s,who.tenant_id,body.series_id) if body.series_id else None
    if body.series_id and (prev is None or prev.staff_id!=body.staff_id):raise services.NotFound("plan not found")
    if prev:
        _require(s,who,prev.location_id,cap)
        if prev.location_id!=body.location_id:raise services.Conflict("move to another location in the owner planning view")
    # The worker must actually be assigned to the destination, not merely known.
    assigned=any(r.role in ("cashier","waiter","kitchen","manager") and r.location_id==body.location_id for r in target.roles)
    if not assigned:
        assigned=s.scalar(select(Register.id).where(Register.tenant_id==who.tenant_id,Register.location_id==body.location_id,
                        Register.active.is_(True),Register.id.in_([g.register_id for g in target.register_grants])).order_by(Register.id).limit(1)) is not None
    if not assigned and "owner" not in who.roles:
        raise services.Forbidden("employee is not assigned to this location")
    try:r=pa.save_work(s,who.tenant_id,body,who.staff_id,now)
    except ValueError as exc:raise services.DomainError("plan could not be saved") from exc
    return _plan_out(s,r)
