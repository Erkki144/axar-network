"""F139: own email identity, published schedule, exact acknowledgment."""
from datetime import timedelta
import uuid
from test_auth import world, settings, Client, MGR_PW  # noqa:F401

P="/api/v1/people"
A="/api/v1/admin/people"
PW="synthetic-worker-password-123"

def onboard(w,owner,sid,email):
    r=owner.post(A+"/portal-invites",{"staff_id":sid,"email":email})
    assert r.status_code==201,r.text
    data=r.json()
    claim={"tenant_id":data["tenant_id"],"code":data["code"],"email":email,"password":PW}
    r=w.c.post(P+"/activate",json=claim)
    assert r.status_code==201,r.text
    secret=r.json()["totp_secret"]
    assert w.c.post(P+"/activate",json=claim).status_code==401
    login={"tenant_id":data["tenant_id"],"email":email.upper(),"password":PW,"totp":w.totp(secret)}
    r=w.c.post(P+"/login",json=login)
    assert r.status_code==200,r.text
    return Client(w.c,r.json()["token"]),secret

def plan(owner,staff,place,start,end,status="approved",series=None,rev=0,job="teenindaja"):
    r=owner.post(A+"/work",{"request_key":str(uuid.uuid4()),"staff_id":staff,"location_id":place,"position":job,"create_position":True,
       "starts_at":start.isoformat(),"ends_at":end.isoformat(),"kind":"plan","status":status,
       "series_id":series,"expected_revision":rev,"correction_note":"Test correction"})
    assert r.status_code==201,r.text
    return r.json()

def test_employee_invite_email_realm_and_exact_published_ack(world):
    w=world; owner=w.admin(); bowner=w.admin("t-b")
    l1=w.ids[("t-a","L1")]; l2=w.ids[("t-a","L2")]
    sid=w.staff(owner,"Worker One",[("cashier",l1),("cashier",l2)],"8123")
    other=w.staff(owner,"Worker Two",[("cashier",l1)],"8124")
    foreign=w.staff(bowner,"Foreign",[("cashier",w.ids[("t-b","L1")])],"8125")
    employee,secret=onboard(w,owner,sid,"worker@example.invalid")
    now=w.clock.at; start=now+timedelta(days=1); end=start+timedelta(hours=2)
    first=plan(owner,sid,l1,start,end)
    other_plan=plan(owner,other,l1,start,end)
    foreign_plan=plan(bowner,foreign,w.ids[("t-b","L1")],start,end)
    for wrong in (other_plan,foreign_plan):
        assert employee.post(P+"/acknowledge",{"series_id":wrong["series_id"],"revision":wrong["revision"]}).status_code==404
    dates="?date_from="+now.date().isoformat()+"&days=7"
    def own():
        r=employee.get(P+"/schedule"+dates); assert r.status_code==200,r.text
        return r.json()["shifts"]
    rows=own(); assert len(rows)==1 and rows[0]["location_id"]==l1
    assert "pay_term_id" not in rows[0] and "created_by" not in rows[0]
    ack={"series_id":first["series_id"],"revision":first["revision"]}
    r=employee.post(P+"/acknowledge",ack,{"X-Form-Key":"employee-ack-0001"}); assert r.status_code==200,r.text
    assert employee.post(P+"/acknowledge",ack,{"X-Form-Key":"employee-ack-0001"}).json()==r.json()
    # Draft edits don't overwrite the published assignment.
    draft=plan(owner,sid,l2,start,end,"draft",first["series_id"],first["revision"],"kokk")
    assert own()[0]["location_id"]==l1
    p=next(x for x in owner.get(A+"/portal-status").json() if x["series_id"]==first["series_id"])
    assert p["revision"]==first["revision"] and p["latest_revision"]==draft["revision"] and p["latest_status"]=="draft"
    final=plan(owner,sid,l2,start,end,"approved",first["series_id"],draft["revision"],"kokk")
    row=own()[0]; assert row["location_id"]==l2 and row["position"]=="kokk"
    assert row["acknowledged_at"] is None and row["previous"]["location_id"]==l1
    assert employee.post(P+"/acknowledge",ack,{"X-Form-Key":"employee-ack-0001"}).status_code==409
    assert employee.post(P+"/acknowledge",{"series_id":final["series_id"],"revision":final["revision"]}).status_code==200
    assert own()[0]["acknowledged_at"]
    cancelled=plan(owner,sid,l2,start,end,"cancelled",final["series_id"],final["revision"],"kokk")
    assert own()[0]["status"]=="cancelled" and own()[0]["acknowledged_at"] is None
    assert employee.post(P+"/acknowledge",{"series_id":final["series_id"],"revision":final["revision"]}).status_code==409
    assert employee.post(P+"/acknowledge",{"series_id":cancelled["series_id"],"revision":cancelled["revision"]}).status_code==200
    for path in ["/api/v1/admin/staff","/api/v1/admin/people/terms","/api/v1/sales","/api/v1/products","/api/v1/reports/daily"]:
        assert employee.get(path).status_code==403,path
    assert owner.get(P+"/schedule").status_code==403
    assert w.c.get(P+"/schedule",headers={"X-Tenant-ID":"t-a","X-Cashier-ID":sid,"X-Role":"owner"}).status_code==401
    # A worker's credentials cannot log into the Office.
    assert w.c.post("/api/v1/auth/login",json={"tenant_id":"t-a","login":"worker@example.invalid","password":PW,"totp":w.totp(secret)}).status_code==401
    assert owner.post(f"/api/v1/admin/staff/{sid}/deactivate",{}).status_code==200
    assert employee.get(P+"/schedule").status_code==401


def test_portal_invite_secret_is_not_saved_and_promotion_does_not_grant_office(world):
    from sqlalchemy import select
    from axar_pos.models import Staff, StaffRole, PeoplePortalInvite, FormAnswer
    w=world; owner=w.admin(); loc=w.ids[("t-a","L1")]
    sid=w.staff(owner,"Worker Three",[("cashier",loc)],"8126")
    first=owner.post(A+"/portal-invites",{"staff_id":sid,"email":"third@example.invalid"},{"X-Form-Key":"portal-invite-key1"})
    assert first.status_code==201
    second=owner.post(A+"/portal-invites",{"staff_id":sid,"email":"third@example.invalid"},{"X-Form-Key":"portal-invite-key1"})
    assert second.status_code==201 and second.json()["code"]!=first.json()["code"]
    claim={"tenant_id":"t-a","code":first.json()["code"],"email":"third@example.invalid","password":PW}
    assert w.c.post(P+"/activate",json=claim).status_code==401
    with w.app.state.session_factory() as s:
        rows=list(s.scalars(select(PeoplePortalInvite).where(PeoplePortalInvite.staff_id==sid)))
        assert all(r.token_hash not in (first.json()["code"],second.json()["code"]) for r in rows)
        assert s.scalar(select(FormAnswer).where(FormAnswer.key=="portal-invite-key1")) is None
    claim["code"]=second.json()["code"]
    activated=w.c.post(P+"/activate",json=claim);assert activated.status_code==201
    secret=activated.json()["totp_secret"]
    # Independent simulation of promotion; credentials remain portal-only.
    with w.app.state.session_factory.begin() as s:
        s.add(StaffRole(tenant_id="t-a",staff_id=sid,role="manager",location_id=loc))
    r=w.c.post("/api/v1/auth/login",json={"tenant_id":"t-a","login":"third@example.invalid","password":PW,"totp":w.totp(secret)})
    assert r.status_code==401
    r=w.c.post(P+"/login",json={"tenant_id":"t-a","email":"third@example.invalid","password":PW,"totp":w.totp(secret)})
    assert r.status_code==200
    assert Client(w.c,r.json()["token"]).get("/api/v1/admin/staff").status_code==403


def test_portal_publication_cannot_overlap_old_visible_shift(world):
    w=world;owner=w.admin();x=w.ids[("t-a","L1")];y=w.ids[("t-a","L2")]
    sid=w.staff(owner,"Worker Four",[("cashier",x)],"8127")
    start=w.clock.at+timedelta(days=1);end=start+timedelta(hours=2)
    old=plan(owner,sid,x,start,end)
    plan(owner,sid,y,start+timedelta(hours=4),end+timedelta(hours=4),"draft",old["series_id"],old["revision"])
    r=owner.post(A+"/work",{"request_key":str(uuid.uuid4()),"staff_id":sid,"location_id":y,"position":"kokk","create_position":True,
        "starts_at":start.isoformat(),"ends_at":end.isoformat(),"kind":"plan","status":"approved"})
    assert r.status_code==400,r.text


def test_portal_cross_staff_ack_db_and_downgrade_evidence(world,settings,database_urls):
    import pytest
    from sqlalchemy import select, text
    from sqlalchemy.exc import IntegrityError
    from axar_pos.db import bind_tenant
    from axar_pos.models import PeopleScheduleAck, PeopleWorkRevision, AppendOnlyViolation
    w=world; owner=w.admin();x=w.ids[("t-a","L1")]
    staff=w.staff(owner,"Worker Five",[("cashier",x)],"8128")
    other=w.staff(owner,"Worker Six",[("cashier",x)],"8129")
    emp,_=onboard(w,owner,staff,"fifth@example.invalid")
    start=w.clock.at+timedelta(days=1);end=start+timedelta(hours=1)
    first=plan(owner,staff,x,start,end)
    second=plan(owner,other,x,start,end)
    assert emp.post(P+"/acknowledge",{"series_id":first["series_id"],"revision":first["revision"]}).status_code==200
    with w.app.state.request_factory() as s:
        bind_tenant(s,"t-a")
        with pytest.raises(IntegrityError):
            s.execute(text("INSERT INTO people_schedule_acks(id,tenant_id,staff_id,work_revision_id,acknowledged_at) VALUES (:id,'t-a',:staff,:revision,:time)"),
                {"id":str(uuid.uuid4()),"staff":staff,"revision":second["id"],"time":w.clock.at})
            s.commit()
        s.rollback()
    with w.app.state.session_factory() as s:
        ack=s.scalar(select(PeopleScheduleAck).where(PeopleScheduleAck.work_revision_id==first["id"]))
        ack.acknowledged_at=w.clock.at+timedelta(days=2)
        with pytest.raises(AppendOnlyViolation):s.commit()
        s.rollback()
    if database_urls[1]:
        from test_migration_late_cost_shares import _migrate
        # F142 now has linked position evidence too, so its independent
        # protective downgrade guard fires before the older portal migration.
        with pytest.raises(RuntimeError,match="Position identity evidence exists"):
            _migrate(database_urls[1],"0066",down=True)
        assert emp.get(P+"/schedule").status_code==200


def test_portal_invite_alone_refuses_downgrade(world,database_urls):
    # No work or position records: isolate the original portal rollback guard.
    w=world; owner=w.admin();x=w.ids[("t-a","L1")]
    sid=w.staff(owner,"Worker Portal Only",[("cashier",x)],"8132")
    employee,_=onboard(w,owner,sid,"portal-only@example.invalid")
    if database_urls[1]:
        import pytest
        from test_migration_late_cost_shares import _migrate
        with pytest.raises(RuntimeError,match="PEOPLE portal evidence exists"):
            _migrate(database_urls[1],"0066",down=True)
    assert employee.get(P+"/schedule").status_code==200
