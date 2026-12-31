"""Private employee schedule. No payroll, device or Office authority."""
from __future__ import annotations

import re
import uuid
from datetime import datetime, date, time, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import select, update, func
from sqlalchemy.exc import IntegrityError
from pydantic import BaseModel, ConfigDict, Field
from typing import Annotated
from . import auth, services, people_admin as pa
from .db import bind_tenant
from .models import Staff, AuthSession, PeoplePortalInvite, PeopleScheduleAck, PeopleWorkRevision, Location

class Input(BaseModel):
    model_config=ConfigDict(extra="forbid")

Email=Annotated[str,Field(min_length=3,max_length=64)]
class InviteIn(Input):
    staff_id: Annotated[str,Field(min_length=1,max_length=36)]
    email: Email

class ActivateIn(Input):
    tenant_id: Annotated[str,Field(min_length=1,max_length=64)]
    code: Annotated[str,Field(min_length=32,max_length=100)]
    email: Email
    password: Annotated[str,Field(min_length=1,max_length=200)]

class LoginIn(Input):
    tenant_id: Annotated[str,Field(min_length=1,max_length=64)]
    email: Email
    password: Annotated[str,Field(min_length=1,max_length=200)]
    totp: Annotated[str,Field(min_length=6,max_length=6)]

class AckIn(Input):
    series_id: Annotated[str,Field(min_length=1,max_length=36)]
    revision: Annotated[int,Field(strict=True,ge=1)]


def canonical_email(value):
    email=value.strip().lower()
    if not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+",email) or len(email)>64:
        raise services.DomainError("enter a valid email address (maximum 64 characters)")
    return email


def invite(s,who,body,now):
    if who.demo or who.kind!="admin" or "owner" not in who.roles or not who.mfa:
        raise services.Forbidden("employee portal invite requires an authenticated owner")
    st=pa._staff(s,who.tenant_id,body.staff_id,lock=True)
    if {r.role for r in st.roles}&set(auth.MANAGER_ROLES) or (st.password_hash and st.credential_kind!="people"):
        raise services.Conflict("use existing Office credentials for a manager")
    email=canonical_email(body.email)
    if s.scalar(select(Staff.id).where(Staff.tenant_id==who.tenant_id,
            func.lower(Staff.login)==email,Staff.id!=st.id)):
        raise services.Conflict("email already assigned to another employee")
    s.execute(update(PeoplePortalInvite).where(PeoplePortalInvite.tenant_id==who.tenant_id,
        PeoplePortalInvite.staff_id==st.id,PeoplePortalInvite.used_at.is_(None),
        PeoplePortalInvite.revoked_at.is_(None)).values(revoked_at=now))
    code=auth.token()
    row=PeoplePortalInvite(id=str(uuid.uuid4()),tenant_id=who.tenant_id,staff_id=st.id,
        email=email,token_hash=auth.token_hash(code),created_by=who.staff_id,created_at=now,
        expires_at=now+timedelta(hours=24))
    s.add(row)
    auth.audit(s,now,"people.invite","ok",tenant_id=who.tenant_id,staff_id=who.staff_id,
        session_id=who.session_id,detail=f"target={st.id}")
    s.commit()
    return {"tenant_id":who.tenant_id,"email":email,"code":code,"expires_at":row.expires_at.isoformat()}


def activate(s,body,box,now):
    bind_tenant(s,body.tenant_id)
    email=canonical_email(body.email)
    q=select(PeoplePortalInvite).where(PeoplePortalInvite.tenant_id==body.tenant_id,
                                      PeoplePortalInvite.token_hash==auth.token_hash(body.code))
    rec=s.scalar(q)
    def invalid(): raise auth.InvalidCredentials("invalid or expired activation")
    if rec is None: invalid()
    # Lock staff first, same lock order as issue/revoke/schedule. Re-read invite.
    st=s.scalar(select(Staff).where(Staff.tenant_id==body.tenant_id,Staff.id==rec.staff_id)
        .with_for_update().execution_options(populate_existing=True))
    rec=s.scalar(q.with_for_update().execution_options(populate_existing=True))
    if (st is None or not st.active or rec is None or rec.email!=email or rec.used_at or
        rec.revoked_at or now>=rec.expires_at or {r.role for r in st.roles}&set(auth.MANAGER_ROLES) or
        (st.password_hash and st.credential_kind!="people")):
        invalid()
    auth.check_password(body.password)
    if s.scalar(select(Staff.id).where(Staff.tenant_id==body.tenant_id,
            func.lower(Staff.login)==email,Staff.id!=st.id)):
        invalid()
    secret=auth.new_totp_secret()
    st.login=email
    st.credential_kind="people"
    st.password_hash=auth.hash_secret(body.password)
    st.totp_secret_enc=box.seal(secret,aad=st.id)
    st.totp_last_step=None
    st.failed_login_attempts=0
    st.login_locked_until=None
    rec.used_at=now
    s.execute(update(AuthSession).where(AuthSession.tenant_id==body.tenant_id,
        AuthSession.staff_id==st.id,AuthSession.kind=="people",AuthSession.revoked_at.is_(None)).values(revoked_at=now))
    auth.audit(s,now,"people.activate","ok",tenant_id=body.tenant_id,staff_id=st.id)
    try: s.commit()
    except IntegrityError:
        s.rollback(); invalid()
    return {"totp_secret":secret,"otpauth_uri":auth.provisioning_uri(secret,f"{body.tenant_id}:{email}","AXAR PEOPLE")}


def published(s,tenant,staff=None):
    """Select last published or withdrawn revision; a newer draft is not published."""
    q=select(PeopleWorkRevision).where(PeopleWorkRevision.tenant_id==tenant,
        PeopleWorkRevision.kind=="plan",PeopleWorkRevision.status.in_(("approved","cancelled")))
    if staff is not None:q=q.where(PeopleWorkRevision.staff_id==staff)
    grouped={}
    for row in s.scalars(q.order_by(PeopleWorkRevision.series_id,PeopleWorkRevision.revision.desc())):
        grouped.setdefault(row.series_id,[]).append(row)
    out={}
    for sid,rs in grouped.items():
        current=rs[0]
        prior=next((x for x in rs[1:] if x.status=="approved"),None)
        if current.status=="approved" or prior is not None:
            out[sid]=(current,prior)
    return out


def _row(r,locs):
    return {"series_id":r.series_id,"revision":r.revision,"location_id":r.location_id,
            "location":locs.get(r.location_id,"Tundmatu koht"),"position":r.position,
            "starts_at":r.starts_at.isoformat(),"ends_at":r.ends_at.isoformat() if r.ends_at else None,
            "status":"cancelled" if r.status=="cancelled" else "published"}


def schedule(s,who,first,days,settings,now):
    tz=ZoneInfo(settings.business_timezone)
    start=datetime.combine(first,time.min,tzinfo=tz)
    stop=datetime.combine(first+timedelta(days=days),time.min,tzinfo=tz)
    locs=dict(s.execute(select(Location.id,Location.name).where(Location.tenant_id==who.tenant_id)).all())
    rows=published(s,who.tenant_id,who.staff_id)
    ack={a.work_revision_id:a.acknowledged_at.isoformat() for a in s.scalars(select(PeopleScheduleAck).where(
        PeopleScheduleAck.tenant_id==who.tenant_id,PeopleScheduleAck.staff_id==who.staff_id))}
    def in_window(r):return r and r.starts_at<stop and (r.ends_at is None or r.ends_at>start)
    result=[]
    for r,old in rows.values():
        if not (in_window(r) or in_window(old)):continue
        row=_row(r,locs);row["acknowledged_at"]=ack.get(r.id)
        row["previous"]=_row(old,locs) if old else None
        result.append(row)
    attendance=[]
    for r in pa.latest_work(s,who.tenant_id,staff_id=who.staff_id,kind="attendance"):
        if r.status=="cancelled" or not in_window(r):continue
        seg=pa._segment(r,None)
        attendance.append({"location":locs.get(r.location_id,"Tundmatu koht"),"position":r.position,
            "starts_at":r.starts_at.isoformat(),"ends_at":r.ends_at.isoformat() if r.ends_at else None,
            "paid_seconds":pa.calc.paid_in_window(seg,start,stop,now.replace(microsecond=0)),
            "status":r.status})
    from .people_punch_review import period as clock_period
    observations=[{"location":locs.get(r["location_id"],"Tundmatu koht"),"position":r.get("position_name"),
                   "starts_at":r["starts_at"],"ends_at":r.get("ends_at"),"status":r["status"]}
                  for r in clock_period(s,who.tenant_id,start,stop,who.staff_id)]
    return {"clock_observations":observations,"name":who.staff_name,"company":who.tenant_name,"timezone":settings.business_timezone,
            "date_from":first.isoformat(),"days":days,"as_of":now.isoformat(),"shifts":sorted(result,key=lambda r:r["starts_at"]),
            "attendance":sorted(attendance,key=lambda r:r["starts_at"])}


def acknowledge(s,who,body,now):
    pa._staff(s,who.tenant_id,who.staff_id,lock=True)
    pair=published(s,who.tenant_id,who.staff_id).get(body.series_id)
    if pair is None:raise services.NotFound("published shift not found")
    r=pair[0]
    if r.revision!=body.revision:raise services.Conflict("schedule changed; refresh")
    a=s.scalar(select(PeopleScheduleAck).where(PeopleScheduleAck.tenant_id==who.tenant_id,
             PeopleScheduleAck.staff_id==who.staff_id,PeopleScheduleAck.work_revision_id==r.id))
    if a is None:
        a=PeopleScheduleAck(id=str(uuid.uuid4()),tenant_id=who.tenant_id,staff_id=who.staff_id,
             work_revision_id=r.id,acknowledged_at=now)
        s.add(a);s.flush()
    s.commit()
    return {"series_id":r.series_id,"revision":r.revision,"acknowledged_at":a.acknowledged_at.isoformat()}


def admin_status(s,tenant):
    rows=published(s,tenant)
    latest={r.series_id:r for r in pa.latest_work(s,tenant,kind="plan")}
    ack={a.work_revision_id:a.acknowledged_at.isoformat() for a in s.scalars(select(PeopleScheduleAck).where(PeopleScheduleAck.tenant_id==tenant))}
    return [{"series_id":r.series_id,"revision":r.revision,"staff_id":r.staff_id,
        "acknowledged_at":ack.get(r.id),"status":r.status,"published_at":r.created_at.isoformat(),
        "location_id":r.location_id,"position":r.position,"starts_at":r.starts_at.isoformat(),
        "ends_at":r.ends_at.isoformat() if r.ends_at else None,
        "latest_revision":latest[r.series_id].revision,"latest_status":latest[r.series_id].status} for r,_ in rows.values()]
