"""Actual PEOPLE API / storage / POS cost link, all figures synthetic."""
from datetime import datetime, timezone
from sqlalchemy import select
from axar_pos.models import Staff, Location, PeoplePayTerm, PeopleWorkRevision
from test_inventory import inv, deliver, recipe, run_worker, GROSS_10_NET
import pytest
from conftest import migration_head

P="/api/v1/admin/people"
DAY="2026-03-10"


def ts(h):
    return f"{DAY}T{h:02d}:00:00Z"


def ok(r, code=201):
    assert r.status_code==code,r.text
    return r.json()


@pytest.fixture
def people(app,a,clock):
    with app.state.session_factory.begin() as s:
        s.add(Staff(id="people-1",tenant_id="t-a",display_name="Synthetic worker",active=True,created_at=clock()))
        second=Location(tenant_id="t-a",code="TIIGER",name="Tiiger")
        s.add(second);s.flush();loc2=second.id
        foreign=s.scalar(select(Location.id).where(Location.tenant_id=="t-b"))
        loc1=s.scalar(select(Location.id).where(Location.tenant_id=="t-a",Location.code=="L1"))
    return a.as_role("owner"),loc1,loc2,foreign


def term(api,key,loc=None,job="*",amount=800,kind="hourly",when=ts(0),minutes=None):
    return api.post(P+"/terms",{"request_key":key,"staff_id":"people-1","location_id":loc,"position":job,"create_position":True,
        "effective_at":when,"kind":kind,"gross_cents":amount,"employer_cost_bp":12500,
        "monthly_paid_minutes":minutes})


def work(api,key,place,job,start,end,*,kind="attendance",status="approved",series=None,rev=0,reason=""):
    return api.post(P+"/work",{"request_key":key,"staff_id":"people-1","location_id":place,"position":job,"create_position":True,
       "kind":kind,"status":status,"starts_at":ts(start),"ends_at":ts(end) if end else None,
       "series_id":series,"expected_revision":rev,"correction_note":reason})


def expense(api,key,loc,cat,cents,rev=0,note=""):
    return api.post(P+"/day-costs",{"request_key":key,"location_id":loc,"business_date":DAY,"category":cat,
        "amount_cents":cents,"status":"confirmed","expected_revision":rev,"note":note})


def result(api):
    return {r["location_id"]:r for r in ok(api.get(P+"/day-result",params={"business_date":DAY}),200)["places"]}


def test_people_costs_link_to_existing_sale_and_stock_and_two_real_locations(a,b,inv,people):
    m,x,y,foreign=people
    base=ok(term(m,"term-base001"));override=ok(term(m,"term-place01",y,"kokk",1000))
    assert ok(term(m,"term-base001"))["id"]==base["id"]
    assert term(m,"term-base001",amount=999).status_code==409
    assert term(m,"term-foreign1",foreign,"kokk").status_code==404
    first=ok(work(m,"work-actual01",x,"teenindaja",6,8))
    second=ok(work(m,"work-actual02",y,"kokk",8,10))
    assert first["pay_term_id"]==base["id"] and second["pay_term_id"]==override["id"]
    assert ok(work(m,"work-actual01",x,"teenindaja",6,8))["id"]==first["id"]
    assert work(m,"work-overlap1",y,"kokk",7,9).status_code==400
    assert work(m,"work-foreign1",foreign,"kokk",5,6).status_code==404
    ok(work(m,"work-plan001",y,"kokk",11,13,kind="plan",status="draft"))
    # Schedule is not actual attendance cost.
    assert result(m)[y]["paid_seconds"]==7200
    assert result(m)[x]["operating_result_cents"] is None
    ok(expense(m,"rent-place001",x,"rent",1000));ok(expense(m,"other-place01",x,"other",500))
    ok(expense(m,"rent-place002",y,"rent",0));ok(expense(m,"other-place02",y,"other",0))
    # Real purchase, recipe and sale. A paid sale is not yet a proven COGS before worker.
    deliver(inv);recipe(inv)
    drawer=a.open_drawer();assert a.sell([("SUPP",20)],20*GROSS_10_NET).status_code==201
    assert result(m)[x]["cogs_cents"] is None
    run_worker(inv)
    r=result(m)
    assert (r[x]["net_revenue_cents"],r[x]["cogs_cents"],r[x]["labour_cents"],r[x]["rent_cents"],
            r[x]["other_cents"],r[x]["operating_result_cents"]) == (20000,2000,2000,1000,500,14500)
    assert r[x]["status"]=="estimated" # no separate operating close has been approved
    assert r[y]["operating_result_cents"]==-2500
    # Backdated/default rate change doesn't rewrite actual hours already recorded.
    ok(term(m,"term-backdate",amount=1200,when=ts(5)))
    assert result(m)[x]["labour_cents"]==2000
    # Approved corrections need explicit reason, exact revision and new evidence.
    assert work(m,"work-correction1",x,"teenindaja",6,8,series=first["series_id"],rev=1).status_code==400
    corrected=ok(work(m,"work-correction2",x,"teenindaja",6,8,series=first["series_id"],rev=1,reason="checked time"))
    assert corrected["revision"]==2 and corrected["pay_term_id"]==base["id"] and corrected["correction_note"]=="checked time"
    assert work(m,"work-stale001",x,"teenindaja",6,8,series=first["series_id"],rev=1,reason="stale").status_code==409
    assert b.as_role("owner").get(P+"/terms").json()==[]
    assert b.as_role("owner").get(P+"/work").json()==[]
    # POS Z gate + explicit review. Management snapshots remain distinct from
    # statutory payroll, and later changes do not rewrite the approved result.
    ok(a.post(f"/api/v1/drawer/{drawer['id']}/close",{"counted_cents":5000+20*GROSS_10_NET}),200)
    ok(m.post("/api/v1/admin/day-closures",{"location_id":x,"business_date":DAY}))
    close_body={"request_key":"cost-close-01","location_id":x,"business_date":DAY,
        "expected_revision":0,"expected_evidence_hash":result(m)[x]["review_hash"],"confirm_attendance_complete":True,"confirm_expenses_complete":True}
    closed=ok(m.post(P+"/day-result/close",close_body))
    assert closed["snapshot"]["operating_result_cents"]==14500 and closed["status"]=="confirmed"
    assert ok(m.post(P+"/day-result/close",close_body))["id"]==closed["id"]
    ok(expense(m,"rent-correct01",x,"rent",1200,rev=1,note="invoice correction"))
    new=result(m)[x]
    assert new["operating_result_cents"]==14300
    assert new["last_close"]["snapshot"]["operating_result_cents"]==14500
    assert new["change_since_close_cents"]==-200
    # Another operator must review the new amount before they can confirm a correction.
    stale={**close_body,"request_key":"cost-close-02","expected_revision":1,"reason":"invoice correction"}
    assert m.post(P+"/day-result/close",stale).status_code==409
    updated=ok(m.post(P+"/day-result/close",{**stale,"expected_evidence_hash":new["review_hash"]}))
    assert updated["snapshot"]["operating_result_cents"]==14300 and updated["revision"]==2
    assert closed["snapshot"]["operating_result_cents"]==14500



def test_monthly_agreement_is_global_and_old_rate_is_linked(people):
    m,x,y,_=people
    row=ok(term(m,"monthly-0001",amount=160000,kind="monthly",minutes=9600))
    assert term(m,"monthly-0002",y,"kokk",amount=160000,kind="monthly",minutes=9600).status_code==400
    assert term(m,"override-no1",y,"kokk",amount=1000).status_code==400
    a=ok(work(m,"monthly-work1",x,"teenindaja",6,8));b=ok(work(m,"monthly-work2",y,"kokk",8,10))
    assert a["pay_term_id"]==b["pay_term_id"]==row["id"]
    d=result(m)
    assert d[x]["labour_cents"]==d[y]["labour_cents"]==2500
    assert d[x]["labour_status"]==d[y]["labour_status"]=="estimated"




def test_database_rejects_cross_tenant_people_refs_even_without_api(app,people):
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError
    from axar_pos.db import bind_tenant
    m,x,y,foreign=people
    base=ok(term(m,"term-base001"))
    # The actual runtime app role is bound to company A, but the referenced
    # location belongs to B. The composite FK must reject it even below API.
    with app.state.request_factory() as s:
        bind_tenant(s,"t-a")
        with pytest.raises(IntegrityError):
            s.execute(text("""INSERT INTO people_day_cost_revisions
                (id,tenant_id,location_id,business_date,category,revision,amount_cents,status,note,
                 request_key,request_hash,created_by,created_at)
                VALUES ('bad-cross-tenant','t-a',:loc,'2026-03-10','rent',1,5,'confirmed','',
                        'invalid-ref','hash','demo','2026-03-10 00:00:00')"""),{"loc":foreign})
            s.commit()
        s.rollback()
    # Immutable term is not a mutable staff credential.
    from axar_pos.models import AppendOnlyViolation
    with app.state.session_factory() as s:
        t=s.scalar(select(PeoplePayTerm).where(PeoplePayTerm.id==base["id"]))
        t.gross_cents=1
        with pytest.raises(AppendOnlyViolation):s.commit()
        s.rollback()


def test_monthly_rent_estimate_is_overridden_not_double_counted_and_plan_is_separate(people):
    m,x,y,_=people
    ok(term(m,"term-base001"))
    ok(work(m,"plan-only001",x,"kokk",8,12,kind="plan",status="draft"))
    ok(m.post(P+"/recurring-costs",{"request_key":"rent-month001","location_id":x,"category":"rent",
        "effective_from":"2026-03-01","monthly_cents":31000,"active":True,"note":"synthetic lease"}))
    row=result(m)[x]
    assert row["rent_cents"]==1000 and row["rent_source"]=="recurring"
    assert row["planned_paid_seconds"]==4*3600 and row["planned_labour_cents"]==4000
    assert row["paid_seconds"] is None and row["labour_cents"] is None
    ok(expense(m,"manual-rent01",x,"rent",1500)) # replaces estimate; never 2500
    row=result(m)[x]
    assert row["rent_cents"]==1500 and row["rent_source"]=="daily"
    assert m.get(P+"/work",params={"business_date":DAY,"days":7}).status_code==200


def test_management_result_cannot_close_without_pos_day_and_cost_evidence(people):
    m,x,_,_=people
    r=m.post(P+"/day-result/close",{"request_key":"close-day-001","location_id":x,"business_date":DAY,
                  "expected_revision":0,"expected_evidence_hash":result(m)[x]["review_hash"],"allow_provisional":True})
    assert r.status_code==409


def test_two_locations_cannot_concurrently_approve_overlapping_work(people):
    from concurrent.futures import ThreadPoolExecutor
    m,x,y,_=people
    ok(term(m,"term-base001"))
    with ThreadPoolExecutor(2) as pool:
        f=pool.submit(work,m,"concurrent-01",x,"kokk",7,9)
        g=pool.submit(work,m,"concurrent-02",y,"teenindaja",8,10)
        assert sorted([f.result().status_code,g.result().status_code])==[201,400]
    assert len(ok(m.get(P+"/work",params={"business_date":DAY}),200))==1


def test_people_migration_refuses_destroying_recorded_evidence(people,app,database_urls):
    from test_migration_late_cost_shares import _migrate
    from sqlalchemy import text
    m,x,y,_=people
    if not database_urls[1]:pytest.skip("real PostgreSQL migration")
    owner=database_urls[1]
    # Empty additive PEOPLE schema can roll back and up without losing existing staff/locations.
    _migrate(owner,"0054",down=True)
    with app.state.admin_engine.connect() as c:
        assert set(c.scalars(text("SELECT version_num FROM alembic_version"))) == {"0054", "0060"}
    assert _migrate(owner,"head")[0]==migration_head()
    with app.state.session_factory() as s:
        assert s.scalar(select(Staff.display_name).where(Staff.id=="people-1"))=="Synthetic worker"
    row=ok(term(m,"term-base001"))
    with pytest.raises(RuntimeError,match="PEOPLE evidence exists"):
        _migrate(owner,"0054",down=True)
    with app.state.admin_engine.connect() as c:
        assert c.scalar(text("select version_num from alembic_version"))==migration_head()
    assert ok(m.get(P+"/terms"),200)[0]["id"]==row["id"]


def test_live_staff_observed_at_current_location_paid_break_and_plan_mismatch(people):
    m,x,y,_=people
    ok(term(m,"term-base001"))
    ok(work(m,"plan-loc-0001",x,"teenindaja",8,12,kind="plan",status="draft"))
    r=m.post(P+"/work",{"request_key":"actual-loc-01","staff_id":"people-1","location_id":y,"position":"kokk","create_position":True,
       "kind":"attendance","status":"draft","starts_at":ts(8),"ends_at":None,
       "breaks":[{"start":"2026-03-10T09:30:00Z","end":None,"paid":True}]})
    ok(r)
    result_doc=ok(m.get(P+"/day-result",params={"business_date":DAY}),200)
    live={r["location_id"]:r for r in result_doc["staffing"]}
    assert live[y]["status"]=="on_break" and live[y]["position"]=="kokk"
    assert live[x]["status"]=="working_elsewhere" and live[x]["plan_publication"]=="draft"
    rows={r["location_id"]:r for r in result_doc["places"]}
    assert rows[y]["paid_seconds"]==7200 # paid break has not reduced the wage
    assert rows[y]["labour_cents"]==2000


def test_calendar_roster_keeps_early_shifts_separate_from_financial_day(people,settings):
    m,x,_,_=people
    settings.business_day_cutoff_hour=5
    ok(term(m,"term-early001",when="2026-03-09T00:00:00Z"))
    early=ok(m.post(P+"/work",{"request_key":"work-early001","staff_id":"people-1","location_id":x,
        "position":"kokk","create_position":True,"kind":"plan","status":"draft","starts_at":"2026-03-09T23:00:00Z","ends_at":"2026-03-10T00:00:00Z"}))
    assert early["id"] not in [r["id"] for r in ok(m.get(P+"/work",params={"business_date":DAY}),200)]
    assert early["id"] in [r["id"] for r in ok(m.get(P+"/work",params={"business_date":DAY,"calendar":True}),200)]


def test_day_cost_request_identity_is_unique_in_migrated_database(app, people):
    """Same tenant/request cannot fund two locations, even below the API."""
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError
    from axar_pos.db import bind_tenant
    m,x,y,_=people
    key="daily-evidence-repeat"
    ok(expense(m,key,x,"rent",1000))
    with app.state.request_factory() as s:
        bind_tenant(s,"t-a")
        with pytest.raises(IntegrityError, match="uq_people_day_cost_request|people_day_cost_revisions.tenant_id, people_day_cost_revisions.request_key"):
            s.execute(text("""INSERT INTO people_day_cost_revisions
                (id,tenant_id,location_id,business_date,category,revision,amount_cents,status,note,
                 request_key,request_hash,created_by,created_at)
                VALUES ('synthetic-duplicate','t-a',:loc,'2026-03-10','rent',1,9000,'confirmed','',
                        :key,'hash','demo','2026-03-10 00:00:00')"""),{"loc":y,"key":key})
            s.commit()
        s.rollback()
    with app.state.request_factory() as s:
        bind_tenant(s,"t-a")
        assert s.execute(text("SELECT location_id, amount_cents FROM people_day_cost_revisions WHERE request_key=:key"),{"key":key}).all()==[(x,1000)]
