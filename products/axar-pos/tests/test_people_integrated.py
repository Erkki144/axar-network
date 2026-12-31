"""One employee: contract preparation, plan, central clock, approval, cost."""
from datetime import timedelta
import pytest
from sqlalchemy import select,text
from test_auth import world,settings  # noqa:F401
from test_people_punch_store import punches, key,ok,P  # noqa:F401
from test_people_portal import onboard,plan
from axar_pos.models import PeopleContractRevision,PeoplePunchObservation,PeopleWorkRevision
from conftest import migration_head

A="/api/v1/admin/people"
C=A+"/contracts"

def test_same_employee_contract_review_plan_clock_and_cost_no_implicit_signature(punches,database_urls):
    w,owner,sid,l1,l2,a,b=punches
    base=w.clock.at
    term=ok(owner.post(A+"/terms",{"request_key":key(),"staff_id":sid,"effective_at":(base-timedelta(hours=1)).isoformat(),
        "kind":"hourly","gross_cents":6000,"employer_cost_bp":10000}))
    employee,_=onboard(w,owner,sid,"integrated-worker@example.invalid")
    now=w.clock.at
    contract=ok(owner.post(C,{"request_key":key(),"staff_id":sid,"title":"Synthetic contract",
        "terms":"Synthetic draft terms, no legal signature","effective_from":now.date().isoformat(),"pay_term_id":term["id"]}))
    published=ok(owner.post(C+"/transition",{"request_key":key(),"series_id":contract["series_id"],"expected_revision":1,
        "expected_hash":contract["content_hash"],"action":"review"}))
    assert employee.get("/api/v1/people/contracts").json()[0]["signature_status"]=="not_verified"
    ack=ok(employee.post("/api/v1/people/contracts/acknowledge",{"series_id":published["series_id"],"revision":published["revision"],
      "content_hash":published["content_hash"]}),200)
    assert ack["signature_status"]=="not_verified"
    shift=plan(owner,sid,l1,now,now+timedelta(minutes=10),job="Teenindaja")
    ok(a.post(P,{"request_key":key(),"kind":"start","plan_revision_id":shift["id"]}))
    w.clock.at+=timedelta(minutes=10);ok(a.post(P,{"request_key":key(),"kind":"end"}))
    r=ok(owner.get(A+"/clock-review"),200)[0]
    ok(owner.post(A+"/clock-review",{"request_key":key(),"source_id":r["source_id"],"source_hash":r["source_hash"],"action":"attendance_draft"}))
    actual=next(x for x in ok(owner.get(A+"/work"),200) if x["kind"]=="attendance")
    approved=ok(owner.post(A+"/work",{"request_key":key(),"staff_id":sid,"location_id":l1,
        "position":actual["position"],"position_id":actual["position_id"],"kind":"attendance","status":"approved",
        "series_id":actual["series_id"],"expected_revision":actual["revision"],"starts_at":actual["starts_at"],
        "ends_at":actual["ends_at"],"breaks":actual["breaks"]}))
    assert approved["pay_term_id"]==term["id"]
    result=next(x for x in ok(owner.get(A+"/day-result"),200)["places"] if x["location_id"]==l1)
    assert result["paid_seconds"]==600 and result["labour_cents"]==1000
    schedule=ok(employee.get("/api/v1/people/schedule"),200)
    assert schedule["attendance"][0]["paid_seconds"]==600
    assert schedule["clock_observations"][0]["status"]=="approved"
    assert "pay_term_id" not in str(schedule) and "content_enc" not in str(schedule)
    if database_urls[1]:
        from test_offline_authority import _migrate
        with pytest.raises(RuntimeError,match="(Private contract|Raw time)"):
            _migrate(database_urls[1],"0086",down=True)
        with w.app.state.admin_engine.connect() as c:
            assert c.scalar(text("SELECT version_num FROM alembic_version"))==migration_head()
        with w.app.state.session_factory() as s:
            assert len(list(s.scalars(select(PeopleContractRevision))))==2
            assert len(list(s.scalars(select(PeoplePunchObservation))))==2
            assert len(list(s.scalars(select(PeopleWorkRevision))))==3
