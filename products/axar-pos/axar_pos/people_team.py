"""Operational roster, independent of private HR and compensation.

A location manager sees only named workers assigned/scheduled/observed in their
authorised locations. No wage, contract, email, PIN, device or private notes.
"""
from datetime import datetime
from sqlalchemy import select
from . import people_admin as pa,people_portal,people_punch_review,services
from .models import Location,Staff,StaffRole,StaffRegisterGrant,Register

def board(s,tenant,day,now,settings,scope=None,location_id=None):
    places={r.id:r.name for r in s.scalars(select(Location).where(Location.tenant_id==tenant))
            if scope is None or r.id in scope}
    if location_id is not None:
        if location_id not in places:raise services.NotFound("location not found")
        places={location_id:places[location_id]}
    start,end=pa.business_window(day,settings)
    def overlaps(r):return r.location_id in places and r.starts_at<end and (r.ends_at is None or r.ends_at>start)
    staff_ids=set()
    assigned={}
    for sid,loc in s.execute(select(StaffRole.staff_id,StaffRole.location_id).where(StaffRole.tenant_id==tenant,
             StaffRole.location_id.in_(places),StaffRole.role.in_(("cashier","waiter","kitchen","manager")))):
        assigned.setdefault(sid,set()).add(loc)
    for sid,loc in s.execute(select(StaffRegisterGrant.staff_id,Register.location_id).join(Register,
            (Register.id==StaffRegisterGrant.register_id)&(Register.tenant_id==StaffRegisterGrant.tenant_id))
            .where(StaffRegisterGrant.tenant_id==tenant,Register.location_id.in_(places),Register.active.is_(True))):
        assigned.setdefault(sid,set()).add(loc)
    staff_ids.update(assigned)
    if scope is None and location_id is None:
        staff_ids.update(s.scalars(select(Staff.id).where(Staff.tenant_id==tenant,Staff.active.is_(True))))
    rows=[]
    def planrow(r,state):
        staff_ids.add(r.staff_id)
        rows.append({"staff_id":r.staff_id,"location_id":r.location_id,"job":r.position,
                     "series_id":r.series_id,"kind":"plan","status":state,"start":r.starts_at.isoformat(),"end":r.ends_at.isoformat() if r.ends_at else None})
    for r,_ in people_portal.published(s,tenant).values():
        if r.status=="approved" and overlaps(r):planrow(r,"published")
    for r in pa.latest_work(s,tenant,kind="plan"):
        if r.status=="draft" and overlaps(r):planrow(r,"draft")
    observed=[r for r in people_punch_review.period(s,tenant,start,end) if r["location_id"] in places]
    linked={r.get("work_series_id") for r in observed if r.get("work_series_id")}
    for r in observed:
        if r["status"]=="explained":continue
        staff_ids.add(r["staff_id"])
        status=r["status"]
        if status=="open":
            paused=bool(r.get("breaks") and r["breaks"][-1]["end"] is None)
            status="observed_break" if paused else "observed_working"
        rows.append({"staff_id":r["staff_id"],"location_id":r["location_id"],"job":r.get("position_name"),
                     "series_id":r.get("work_series_id"),"kind":"clock","status":status,"start":r["starts_at"],"end":r.get("ends_at"),
                     "plan_start":r.get("planned_start"),"plan_end":r.get("planned_end")})
    for r in pa.latest_work(s,tenant,kind="attendance"):
        if r.series_id in linked or r.status=="cancelled" or not overlaps(r):continue
        staff_ids.add(r.staff_id)
        state="approved" if r.status=="approved" else "draft"
        if r.starts_at<=now and r.ends_at is None:state="recorded_open"
        rows.append({"staff_id":r.staff_id,"location_id":r.location_id,"job":r.position,
                     "series_id":r.series_id,"kind":"attendance","status":state,"start":r.starts_at.isoformat(),"end":r.ends_at.isoformat() if r.ends_at else None})
    people={r.id:{"id":r.id,"name":r.display_name,"active":r.active,"assigned_location_ids":sorted(assigned.get(r.id,set()))}
            for r in s.scalars(select(Staff).where(Staff.tenant_id==tenant,Staff.id.in_(staff_ids)))
            if r.active or any(v["staff_id"]==r.id for v in rows)}
    rows=[r for r in rows if r["staff_id"] in people]
    # Time-aligned planned coverage: absent evidence is not proof of absence.
    for r in rows:
        if r["kind"]!="plan" or r["status"]!="published":continue
        a=datetime.fromisoformat(r["start"]);b=datetime.fromisoformat(r["end"])
        candidates=[x for x in rows if x["kind"]!="plan" and x["staff_id"]==r["staff_id"] and
                    x["location_id"]==r["location_id"] and x["status"]!="held" and
                    datetime.fromisoformat(x["start"])<b and
                    (x["end"] is None or datetime.fromisoformat(x["end"])>a)]
        matching=[x for x in candidates if x["job"] and x["job"].casefold()==r["job"].casefold()]
        if matching:r["coverage"]="observed"
        elif candidates:r["coverage"]="different_job"
        elif now<a:r["coverage"]="upcoming"
        elif now>=b:r["coverage"]="ended_unrecorded"
        else:r["coverage"]="not_recorded"
    return {"day":day.isoformat(),"as_of":now.isoformat(),"timezone":settings.business_timezone,
            "locations":[{"id":k,"name":v} for k,v in sorted(places.items(),key=lambda x:x[1].casefold())],
            "employees":sorted(people.values(),key=lambda x:x["name"].casefold()),
            "rows":sorted(rows,key=lambda x:(places[x["location_id"]].casefold(),x["job"] or "",x["start"],x["kind"],x["staff_id"])),
            "observation_note":"Central confirmed observations only; no record does not prove absence."}
