"""F140: shared cost source, allocation and day conservation; all synthetic."""
from datetime import date
import calendar
import random

def test_shared_month_matrix_conserves_both_axes_and_unassigned():
    from axar_pos.people_shared_cost import month_matrix
    m=month_matrix(280000,date(2027,6,1),{"illu":5000,"tiiger":3000,"elsewhere":2000})
    totals={k:sum(day[k] for day in m.values()) for k in next(iter(m.values()))}
    assert totals=={"illu":140000,"tiiger":84000,"elsewhere":56000,"unallocated":0}
    assert sum(map(sum,(d.values() for d in m.values())))==280000
    m=month_matrix(280001,date(2027,6,1),{"illu":5000,"tiiger":3000})
    assert sum(d["unallocated"] for d in m.values())==56000
    assert sum(sum(d.values()) for d in m.values())==280001
    # A location selection reads existing allocations; it cannot reallocate.
    assert sum(d["illu"] for d in m.values())==140001

def test_seasonal_payment_is_not_automatically_monthly_accrual():
    from axar_pos.people_shared_cost import payment_schedule,month_matrix
    weights={m:(1400 if m in (6,7,8) else 300 if m in (4,5,9,10) else 120) for m in range(1,13)}
    paid=payment_schedule(1200000,weights)
    assert sum(paid.values())==1200000
    assert (paid[1],paid[4],paid[6])==(24000,60000,280000)
    # Choose constant monthly accrual; payment schedule alone cannot set expense.
    jan=month_matrix(100000,date(2027,1,1),{"illu":6000,"tiiger":4000})
    assert sum(sum(x.values()) for x in jan.values())==100000
    assert paid[1]!=100000

def test_matrix_exact_random_periods_and_signed_adjustments():
    from axar_pos.people_shared_cost import month_matrix
    from axar_pos.people_costing import allocate_cents,monthly_daily_amount
    rng=random.Random(140)
    for _ in range(500):
        month=date(2028,rng.randrange(1,13),1)
        total=rng.randint(-250000,250000)
        weights={"a":rng.randrange(5000),"b":rng.randrange(5000)}
        w={**weights,"unallocated":10000-sum(weights.values())}
        result=month_matrix(total,month,weights)
        expected=allocate_cents(total,w)
        assert len(result)==calendar.monthrange(month.year,month.month)[1]
        assert {k:sum(day[k] for day in result.values()) for k in w}==expected
        for d,row in result.items():
            assert sum(row.values())==(-1 if total<0 else 1)*monthly_daily_amount(abs(total),d)
            assert all(v>=0 for v in row.values()) if total>=0 else all(v<=0 for v in row.values())


from test_people_admin import people, term, work, expense, result, ok, DAY, P  # noqa:F401

def test_actual_shared_cost_replaces_estimate_and_unallocated_is_visible(people,a):
    m,x,y,foreign=people
    ok(term(m,"term-shared001"))
    ok(work(m,"work-shared001",x,"teenindaja",6,8))
    ok(work(m,"work-shared002",y,"kokk",8,10))
    for loc in (x,y):
        ok(expense(m,f"rent-local-{loc}",loc,"rent",0))
        ok(expense(m,f"other-local-{loc}",loc,"other",0))
    def body(**kw):
        return {"pool_key":"shared-rent-synthetic","name":"Synthetic contract","category":"rent",
            "period_start":"2026-03-01","accrual_cents":31000,"payment_due_cents":93000,
            "status":"estimated","expected_revision":0,"request_key":"shared-cost-key1",
            "weights":[{"location_id":x,"weight_bp":5000},{"location_id":y,"weight_bp":3000}],**kw}
    first=ok(m.post(P+"/shared-costs",body()))
    assert first["allocated_cents"]=={str(x):15500,str(y):9300,"unallocated":6200}
    assert ok(m.post(P+"/shared-costs",body()))["id"]==first["id"]
    r=ok(m.get(P+"/day-result",params={"business_date":DAY}),200)
    by={p["location_id"]:p for p in r["places"]}
    assert r["shared_unallocated"]["rent"]==200
    assert by[x]["rent_cents"]==500 and by[y]["rent_cents"]==300
    assert by[x]["operating_result_cents"]==-2500 and by[y]["operating_result_cents"]==-2300
    assert by[x]["shared_cost_revision_ids"]==[first["id"]]
    drawer=a.open_drawer()
    ok(a.post(f"/api/v1/drawer/{drawer['id']}/close",{"counted_cents":5000}),200)
    ok(m.post("/api/v1/admin/day-closures",{"location_id":x,"business_date":DAY}))
    before=result(m)[x]
    closed=ok(m.post(P+"/day-result/close",{"location_id":x,"business_date":DAY,
        "request_key":"shared-close-key1","expected_revision":0,"expected_evidence_hash":before["review_hash"],
        "allow_provisional":True,"confirm_attendance_complete":True,"confirm_expenses_complete":True}))
    assert closed["status"]=="provisional" and closed["snapshot"]["operating_result_cents"]==-2500
    next_body=body(accrual_cents=62000,payment_due_cents=0,status="confirmed",
        source_ref="SYNTHETIC-INVOICE:1",expected_revision=1,request_key="shared-cost-key2")
    actual=ok(m.post(P+"/shared-costs",next_body))
    assert ok(m.post(P+"/shared-costs",next_body))["id"]==actual["id"]
    r2=ok(m.get(P+"/day-result",params={"business_date":DAY}),200)
    rows={p["location_id"]:p for p in r2["places"]}
    assert rows[x]["rent_cents"]==1000 and rows[x]["operating_result_cents"]==-3000
    assert rows[x]["review_hash"]!=before["review_hash"]
    assert rows[x]["last_close"]["snapshot"]["operating_result_cents"]==-2500 and rows[x]["change_since_close_cents"]==-500
    assert rows[x]["shared_cost_revision_ids"]==[actual["id"]]
    assert r2["shared_unallocated"]["rent"]==400
    assert m.post(P+"/shared-costs",body(pool_key="duplicate",status="confirmed",source_ref="synthetic-invoice:1",request_key="shared-cost-key3")).status_code==409
    assert m.post(P+"/shared-costs",body(pool_key="foreign",weights=[{"location_id":foreign,"weight_bp":10000}],request_key="shared-cost-key4")).status_code==404


def test_shared_cost_composite_fk_and_immutable_history(people,app,database_urls):
    import pytest
    from sqlalchemy import text,select
    from sqlalchemy.exc import IntegrityError
    from axar_pos.db import bind_tenant
    from axar_pos.models import PeopleSharedCostRevision,AppendOnlyViolation
    m,x,_,foreign=people
    r=ok(m.post(P+"/shared-costs",{"pool_key":"pool-proof","name":"Synthetic pool","period_start":"2026-03-01",
        "category":"rent","accrual_cents":100,"status":"estimated","request_key":"pool-proof-key1",
        "weights":[{"location_id":x,"weight_bp":10000}]}))
    with app.state.request_factory() as s:
        bind_tenant(s,"t-a")
        with pytest.raises(IntegrityError):
            s.execute(text("INSERT INTO people_shared_cost_weights(id,tenant_id,revision_id,location_id,weight_bp) VALUES ('bad-pool-weight','t-a',:revision,:loc,1)"),{"revision":r["id"],"loc":foreign})
            s.commit()
        s.rollback()
    with app.state.session_factory() as s:
        stored=s.scalar(select(PeopleSharedCostRevision).where(PeopleSharedCostRevision.id==r["id"]))
        stored.accrual_cents=0
        with pytest.raises(AppendOnlyViolation):s.commit()
        s.rollback()
    if database_urls[1]:
        from test_migration_late_cost_shares import _migrate
        with pytest.raises(RuntimeError,match="Shared cost evidence exists"):
            _migrate(database_urls[1],"0067",down=True)
        assert ok(m.get(P+"/shared-costs",params={"period":"2026-03-01"}),200)[0]["id"]==r["id"]


def test_opening_contribution_is_not_full_day_result():
    from axar_pos.people_shared_cost import incremental_contribution
    # Fictional scenario. A committed cost does not vanish merely by closing.
    assert 12000-4500-5000-4000==-1500
    assert incremental_contribution(12000,4500,5000)==2500
