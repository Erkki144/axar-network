"""Private employment-document preparation. A review acknowledgement is not a signature.

No document state changes eligibility, pay, work history or authority. Real verified
signature/activation and retention workflows are separate gates, not simulated here.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from . import auth, services, people_admin as pa
from .models import PeopleContractRevision as Revision, PeopleContractAcknowledgment as Ack, PeoplePayTerm, Tenant

Id = Annotated[str, Field(min_length=1,max_length=36)]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Text = Annotated[str, Field(min_length=1,max_length=12000)]
Version = Annotated[int, Field(strict=True,ge=0)]

class DraftIn(pa.Input):
    staff_id: Id
    series_id: Id | None = None
    expected_revision: Version = 0
    kind: Literal["employment","amendment","termination"] = "employment"
    parent_series_id: Id | None = None
    pay_term_id: Id | None = None
    effective_from: date
    effective_until: date | None = None
    title: Annotated[str,Field(min_length=1,max_length=200)]
    terms: Text

class ReviewIn(pa.Input):
    series_id: Id
    expected_revision: Version
    expected_hash: Digest
    action: Literal["review","withdraw"]

class AckIn(BaseModel):
    model_config=ConfigDict(extra="forbid")
    series_id: Id
    revision: Version
    content_hash: Digest

def require_owner(who):
    if who.demo or who.kind!="admin" or "owner" not in who.roles or not who.mfa:
        raise services.Forbidden("private contracts require an authenticated owner")

def require_employee(who):
    if who.demo or who.kind!="people" or not who.mfa:
        raise services.Forbidden("employee document review requires private employee authentication")

def _current(s,tenant,series,staff=None):
    q=select(Revision).where(Revision.tenant_id==tenant,Revision.series_id==series)
    if staff is not None:q=q.where(Revision.staff_id==staff)
    return s.scalar(q.order_by(Revision.revision.desc()).limit(1))

def _canonical(data):
    return json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(",",":"))

def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

def _aad(r):
    return "people-contract-v1:"+":".join((r.tenant_id,r.staff_id,r.series_id,str(r.revision),r.id))

def _unlock(box,r):
    raw=box.open(r.content_enc,aad=_aad(r))
    if _digest(raw)!=r.content_hash:
        raise services.Conflict("document content cannot be verified")
    return json.loads(raw)

def _same(old,body,who):
    if old is not None and (old.request_hash!=pa._hash(body) or old.created_by!=who.staff_id):
        raise services.Conflict("document request key already used")
    return old

def _replay(s,who,body):
    return _same(s.scalar(select(Revision).where(Revision.tenant_id==who.tenant_id,
                          Revision.request_key==body.request_key)),body,who)

def _new(s,who,body,box,now,*,staff,series,revision,state,kind,parent,term,payload):
    raw=_canonical(payload)
    row=Revision(id=pa._uuid(),tenant_id=who.tenant_id,staff_id=staff,series_id=series,
                 revision=revision,state=state,kind=kind,parent_series_id=parent,pay_term_id=term,
                 content_hash=_digest(raw),request_key=body.request_key,request_hash=pa._hash(body),
                 created_by=who.staff_id,created_at=now)
    row.content_enc=box.seal(raw,aad=_aad(row))
    s.add(row);s.flush()
    auth.audit(s,now,"people.contract."+state,"ok",tenant_id=who.tenant_id,staff_id=who.staff_id,
               session_id=who.session_id,detail=f"document={row.id}")
    return row

def save_draft(s,who,body,box,now):
    require_owner(who)
    old=_replay(s,who,body)
    if old:return old
    st=pa._staff(s,who.tenant_id,body.staff_id,active=False,lock=True)
    old=_replay(s,who,body)
    if old:return old
    current=_current(s,who.tenant_id,body.series_id,st.id) if body.series_id else None
    if body.series_id and current is None:raise services.NotFound("document not found")
    if body.expected_revision!=(current.revision if current else 0):
        raise services.Conflict("document version changed")
    if current and (current.state!="draft" or current.kind!=body.kind or current.parent_series_id!=body.parent_series_id):
        raise services.Conflict("reviewed document is immutable; prepare a linked document")
    if not body.title.strip() or not body.terms.strip():
        raise services.DomainError("title and terms must not be blank")
    if body.effective_until and body.effective_until<body.effective_from:
        raise services.DomainError("end precedes effective date")
    if (body.kind=="employment") != (body.parent_series_id is None):
        raise services.DomainError("amendment or termination needs a linked document")
    if body.parent_series_id:
        parent=_current(s,who.tenant_id,body.parent_series_id,st.id)
        if not parent or parent.kind!="employment" or parent.state!="review":
            raise services.DomainError("link to a current employee contract review")
        if parent.series_id==body.series_id:raise services.DomainError("document cannot link to itself")
    term=None
    if body.pay_term_id:
        term=s.scalar(select(PeoplePayTerm).where(PeoplePayTerm.tenant_id==who.tenant_id,
                      PeoplePayTerm.staff_id==st.id,PeoplePayTerm.id==body.pay_term_id))
        if term is None:raise services.NotFound("pay term not found")
    company=s.get(Tenant,who.tenant_id)
    payload={"title":body.title.strip(),"terms":body.terms.strip(),
             "employer":company.name,"employee":st.display_name,
             "effective_from":body.effective_from.isoformat(),
             "effective_until":body.effective_until.isoformat() if body.effective_until else None,
             "kind":body.kind,"parent_series_id":body.parent_series_id,
             "pay_term":pa.term_out(term) if term else None}
    return _new(s,who,body,box,now,staff=st.id,series=body.series_id or pa._uuid(),
                revision=body.expected_revision+1,state="draft",kind=body.kind,parent=body.parent_series_id,
                term=body.pay_term_id,payload=payload)

def transition(s,who,body,box,now):
    require_owner(who)
    old=_replay(s,who,body)
    if old:return old
    current=_current(s,who.tenant_id,body.series_id)
    if not current:raise services.NotFound("document not found")
    pa._staff(s,who.tenant_id,current.staff_id,active=False,lock=True)
    old=_replay(s,who,body)
    if old:return old
    current=_current(s,who.tenant_id,body.series_id)
    if current.revision!=body.expected_revision or current.content_hash!=body.expected_hash:
        raise services.Conflict("document version changed")
    if (body.action=="review" and current.state!="draft") or current.state=="withdrawn":
        raise services.Conflict("document cannot make that transition")
    if body.action=="review" and current.parent_series_id:
        parent=_current(s,who.tenant_id,current.parent_series_id,current.staff_id)
        if not parent or parent.state!="review":
            raise services.Conflict("linked contract review is no longer current")
    payload=_unlock(box,current)
    return _new(s,who,body,box,now,staff=current.staff_id,series=current.series_id,
                revision=current.revision+1,state="review" if body.action=="review" else "withdrawn",
                kind=current.kind,parent=current.parent_series_id,term=current.pay_term_id,payload=payload)

def out(s,r,box=None):
    ack=s.scalar(select(Ack).where(Ack.tenant_id==r.tenant_id,Ack.staff_id==r.staff_id,Ack.contract_revision_id==r.id))
    data={"id":r.id,"series_id":r.series_id,"staff_id":r.staff_id,"revision":r.revision,
          "state":r.state,"kind":r.kind,"content_hash":r.content_hash,
          "created_at":r.created_at.isoformat(),"signature_status":"not_verified",
          "acknowledged_at":ack.acknowledged_at.isoformat() if ack else None}
    if box is not None:data["document"]=_unlock(box,r)
    return data

def listing(s,who,staff=None):
    if who.kind=="people":
        require_employee(who);staff=who.staff_id
    else:require_owner(who)
    q=select(Revision).where(Revision.tenant_id==who.tenant_id)
    if staff:q=q.where(Revision.staff_id==staff)
    latest={}
    for r in s.scalars(q.order_by(Revision.series_id,Revision.revision.desc())):
        latest.setdefault(r.series_id,r)
    return [out(s,r) for r in latest.values() if who.kind!="people" or r.state=="review"]

def history(s,who,series):
    require_owner(who)
    rows=list(s.scalars(select(Revision).where(Revision.tenant_id==who.tenant_id,
         Revision.series_id==series).order_by(Revision.revision.desc())))
    if not rows:raise services.NotFound("document not found")
    return [out(s,r) for r in rows]

def detail(s,who,series,box,now,revision=None):
    if who.kind=="people":
        require_employee(who);staff=who.staff_id
    else:require_owner(who);staff=None
    if revision is not None:
        require_owner(who)
        r=s.scalar(select(Revision).where(Revision.tenant_id==who.tenant_id,
                   Revision.series_id==series,Revision.revision==revision))
    else:r=_current(s,who.tenant_id,series,staff)
    if not r or (who.kind=="people" and r.state!="review"):
        raise services.NotFound("document not found")
    data=out(s,r,box)
    auth.audit(s,now,"people.contract.read","ok",tenant_id=who.tenant_id,staff_id=who.staff_id,
               session_id=who.session_id,detail=f"document={r.id}")
    return data

def acknowledge(s,who,body,now):
    require_employee(who)
    pa._staff(s,who.tenant_id,who.staff_id,lock=True)
    r=_current(s,who.tenant_id,body.series_id,who.staff_id)
    if not r or r.state=="draft":raise services.NotFound("document not found")
    if r.state!="review" or r.revision!=body.revision or r.content_hash!=body.content_hash:
        raise services.Conflict("document review is no longer current")
    a=s.scalar(select(Ack).where(Ack.tenant_id==who.tenant_id,Ack.staff_id==who.staff_id,Ack.contract_revision_id==r.id))
    if a is None:
        a=Ack(id=pa._uuid(),tenant_id=who.tenant_id,staff_id=who.staff_id,
              contract_revision_id=r.id,content_hash=r.content_hash,acknowledged_at=now)
        s.add(a);s.flush()
        auth.audit(s,now,"people.contract.read_ack","ok",tenant_id=who.tenant_id,staff_id=who.staff_id,
                   session_id=who.session_id,detail=f"document={r.id}")
    return out(s,r)
