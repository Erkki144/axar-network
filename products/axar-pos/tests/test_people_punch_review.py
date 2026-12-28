"""Actual plan -> clock -> draft -> approval -> location labour."""
from datetime import timedelta
from test_people_punch_store import punches,world,settings,key,ok,P  # noqa:F401

A="/api/v1/admin/people"
R=A+"/clock-review"

def test_two_location_plans_and_clock_approval_match_exact_minutes_and_cents(punches):
    w,owner,sid,l1,l2,a,b=punches
    now=w.clock.at
    job=ok(owner.post(A+"/positions",{"request_key":key(),"name":"Teenindaja"}))
    cook=ok(owner.post(A+"/positions",{"request_key":key(),"name":"Kokk"}))
    base=ok(owner.post(A+"/terms",{"request_key":key(),"staff_id":sid,"effective_at":(now-timedelta(hours=1)).isoformat(),
        "kind":"hourly","gross_cents":6000,"employer_cost_bp":10000}))
    override=ok(owner.post(A+"/terms",{"request_key":key(),"staff_id":sid,"location_id":l2,"position":"Kokk",
        "position_id":cook["id"],"effective_at":(now-timedelta(hours=1)).isoformat(),"kind":"hourly","gross_cents":12000,"employer_cost_bp":10000}))
    def plan(place,pos,start,end):
        return ok(owner.post(A+"/work",{"request_key":key(),"staff_id":sid,"location_id":place,"position":pos["name"],
            "position_id":pos["id"],"kind":"plan","status":"approved","starts_at":start.isoformat(),"ends_at":end.isoformat()}))
    first=plan(l1,job,now,now+timedelta(minutes=6))
    second=plan(l2,cook,now+timedelta(minutes=7),now+timedelta(minutes=11))
    def day():
        return {r["location_id"]:r for r in ok(owner.get(A+"/day-result"),200)["places"]}
    begin=ok(a.post(P,{"request_key":key(),"kind":"start","plan_revision_id":first["id"]}))
    assert day()[l1]["clock_pending_count"]==1 and day()[l1]["labour_cents"] is None
    w.clock.at+=timedelta(minutes=2);ok(a.post(P,{"request_key":key(),"kind":"break_start"}))
    w.clock.at+=timedelta(minutes=1);ok(a.post(P,{"request_key":key(),"kind":"break_end"}))
    w.clock.at+=timedelta(minutes=3);ok(a.post(P,{"request_key":key(),"kind":"end"}))
    row=next(x for x in ok(owner.get(R),200) if x["source_id"]==begin["id"])
    assert row["planned_start"]==first["starts_at"] and row["status"]=="unreviewed"
    req={"request_key":key(),"source_id":row["source_id"],"source_hash":row["source_hash"],"action":"attendance_draft","breaks_paid":[False]}
    assert owner.post(R,{**req,"request_key":key(),"breaks_paid":[]}).status_code==400
    result=ok(owner.post(R,req));assert ok(owner.post(R,req))==result
    assert day()[l1]["labour_cents"] is None
    w.clock.at+=timedelta(minutes=1)
    start2=ok(b.post(P,{"request_key":key(),"kind":"start","plan_revision_id":second["id"]}))
    w.clock.at+=timedelta(minutes=4);ok(b.post(P,{"request_key":key(),"kind":"end"}))
    row2=next(x for x in ok(owner.get(R),200) if x["source_id"]==start2["id"])
    ok(owner.post(R,{"request_key":key(),"source_id":row2["source_id"],"source_hash":row2["source_hash"],"action":"attendance_draft"}))
    drafts=[x for x in ok(owner.get(A+"/work"),200) if x["kind"]=="attendance"]
    assert len(drafts)==2 and all(r["status"]=="draft" for r in drafts)
    for r in drafts:
        d=ok(owner.post(A+"/work",{"request_key":key(),"staff_id":sid,"location_id":r["location_id"],"position":r["position"],
             "position_id":r["position_id"],"kind":"attendance","status":"approved","series_id":r["series_id"],
             "expected_revision":r["revision"],"starts_at":r["starts_at"],"ends_at":r["ends_at"],"breaks":r["breaks"]}))
        assert d["pay_term_id"]==(base["id"] if r["location_id"]==l1 else override["id"])
    result=day()
    assert result[l1]["paid_seconds"]==300 and result[l1]["labour_cents"]==500
    assert result[l2]["paid_seconds"]==240 and result[l2]["labour_cents"]==800
    assert all(result[l]["clock_pending_count"]==0 for l in (l1,l2))

def test_held_clock_requires_explanation_and_never_creates_work(punches):
    w,owner,sid,l1,l2,a,b=punches
    held=ok(a.post(P,{"request_key":key(),"kind":"end"}))
    row=ok(owner.get(R),200)[0]
    assert held["state"]=="held" and row["status"]=="held"
    req={"request_key":key(),"source_id":row["source_id"],"source_hash":row["source_hash"],"action":"held_explained"}
    assert owner.post(R,req).status_code==400
    assert ok(owner.post(R,{**req,"note":"Worker confirmed no shift was started"}))["outcome"]=="held_explained"
    assert ok(owner.get(R),200)[0]["status"]=="explained"
    assert ok(owner.get(A+"/work"),200)==[]
