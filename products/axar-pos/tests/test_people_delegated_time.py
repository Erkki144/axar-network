"""Operational review and approval separated, exact source and current scope."""
from datetime import timedelta
from test_auth import world,settings,shop  # noqa:F401
from test_office_places import manager_office
from test_people_access import configure
from test_people_punch_store import key,ok
from test_people_portal import plan

A="/api/v1/admin/people"
C=A+"/team-clock"
P="/api/v1/people/punches"

def test_two_distinct_manager_capabilities_review_and_approve_without_wage_access(world,shop):
    w=world;owner=shop["adm"];l1=w.ids[("t-a","L1")];l2=w.ids[("t-a","L2")]
    worker=w.staff(owner,"Synthetic shift worker",[("cashier",l1),("kitchen",l2)],"8192")
    m1=w.staff(owner,"Synthetic reviewer",[("manager",l1)],"8193")
    m2=w.staff(owner,"Synthetic approver",[("manager",l1)],"8194")
    reviewer=manager_office(shop,w,m1,login="time-reviewer")
    approver=manager_office(shop,w,m2,login="time-approver")
    ok(configure(owner,m1,[{"location_id":l1,"attendance_review":"allow"}]),200)
    ok(configure(owner,m2,[{"location_id":l1,"attendance_approve":"allow"}]),200)
    till=w.till(w.device(owner,loc="L1"),worker,"8192")
    other=w.till(w.device(owner,loc="L2"),worker,"8192")
    now=w.clock.at
    term=ok(owner.post(A+"/terms",{"request_key":key(),"staff_id":worker,"effective_at":(now-timedelta(hours=1)).isoformat(),
                                   "kind":"hourly","gross_cents":6000,"employer_cost_bp":10000}))
    first=plan(owner,worker,l1,now,now+timedelta(minutes=6),job="Teenindaja")
    next_plan=plan(owner,worker,l2,now+timedelta(minutes=7),now+timedelta(minutes=10),job="Kokk")
    start=ok(till.post(P,{"request_key":key(),"kind":"start","plan_revision_id":first["id"]}))
    w.clock.at+=timedelta(minutes=2);ok(till.post(P,{"request_key":key(),"kind":"break_start"}))
    w.clock.at+=timedelta(minutes=1);ok(till.post(P,{"request_key":key(),"kind":"break_end"}))
    w.clock.at+=timedelta(minutes=3);ok(till.post(P,{"request_key":key(),"kind":"end"}))
    w.clock.at+=timedelta(minutes=1);other_source=ok(other.post(P,{"request_key":key(),"kind":"start","plan_revision_id":next_plan["id"]}))
    w.clock.at+=timedelta(minutes=3);ok(other.post(P,{"request_key":key(),"kind":"end"}))
    q=ok(reviewer.get(C),200);assert len(q)==1 and q[0]["source_id"]==start["id"] and q[0]["can_review"]
    assert other_source["id"] not in str(q)
    assert all(v not in str(q) for v in ("pay_term_id","gross_cents","device_id"))
    req={"request_key":key(),"source_id":q[0]["source_id"],"source_hash":q[0]["source_hash"],"action":"attendance_draft","breaks_paid":[False]}
    assert approver.post(C+"/review",req).status_code==403
    result=ok(reviewer.post(C+"/review",req));assert "pay_term_id" not in result
    row=ok(approver.get(C),200)[0];assert row["can_approve"] and not row["can_review"]
    vote={"request_key":key(),"series_id":row["work_series_id"],"expected_revision":row["work_revision"],"note":"Synthetic exact time confirmed"}
    assert reviewer.post(C+"/approve",vote).status_code==403
    approved=ok(approver.post(C+"/approve",vote));assert approved["status"]=="approved"
    assert ok(approver.post(C+"/approve",vote))==approved
    result=next(r for r in ok(owner.get(A+"/day-result"),200)["places"] if r["location_id"]==l1)
    assert result["paid_seconds"]==300 and result["labour_cents"]==500
    assert approver.get(A+"/terms").status_code==403
    ok(configure(owner,m2,[{"location_id":l1,"attendance_approve":"deny"}]),200)
    assert approver.post(C+"/approve",vote).status_code==403
    assert ok(approver.get(C),200)==[]

def test_manager_cannot_review_own_raw_time(world,shop):
    w=world;owner=shop["adm"];loc=w.ids[("t-a","L1")]
    mid=w.staff(owner,"Synthetic self",[("manager",loc)],"8195")
    mgr=manager_office(shop,w,mid,login="self-time")
    ok(configure(owner,mid,[{"location_id":loc,"attendance_review":"allow","attendance_approve":"allow"}]),200)
    till=w.till(w.device(owner,loc="L1"),mid,"8195")
    raw=ok(till.post(P,{"request_key":key(),"kind":"end"}))
    q=ok(mgr.get(C),200)[0]
    assert q["source_id"]==raw["id"] and not q["can_review"] and not q["can_approve"]
    assert mgr.post(C+"/review",{"request_key":key(),"source_id":q["source_id"],"source_hash":q["source_hash"],"action":"held_explained","note":"Synthetic explanation"}).status_code==403
