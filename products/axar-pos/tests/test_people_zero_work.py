"""F141: no recorded hours is not evidence of no work. All synthetic."""
from test_people_admin import people,result,expense,term,work,ok,DAY,P  # noqa:F401

def test_closed_kiosk_no_work_requires_evidence_and_late_work_reopens_review(people):
    m,x,_,_=people
    ok(expense(m,"rent-zero-work",x,"rent",0))
    ok(expense(m,"other-zero-work",x,"other",0))
    ok(m.post(P+"/shared-costs",{"pool_key":"closed-kiosk-rent","name":"Synthetic closed kiosk",
       "period_start":"2026-03-01","category":"rent","accrual_cents":31000,"payment_due_cents":0,
       "status":"confirmed","source_ref":"SYNTHETIC-CLOSED:1","request_key":"closed-kiosk-pool",
       "weights":[{"location_id":x,"weight_bp":10000}]}))
    assert result(m)[x]["labour_cents"] is None
    body={"location_id":x,"business_date":DAY,"status":"declared","expected_revision":0,
          "reason":"Kiosk was closed and no employee worked there","request_key":"closed-kiosk-zero","no_allocated_labour":True}
    assert m.post(P+"/zero-work",{**body,"no_allocated_labour":False,"request_key":"closed-kiosk-no-cost-unknown"}).status_code==400
    proof=ok(m.post(P+"/zero-work",body))
    assert ok(m.post(P+"/zero-work",body))["id"]==proof["id"]
    row=result(m)[x]
    assert row["labour_cents"]==0 and row["paid_seconds"]==0 and row["operating_result_cents"]==-1000
    assert row["zero_work_review"]["id"]==proof["id"]
    ok(m.post("/api/v1/admin/day-closures",{"location_id":x,"business_date":DAY}))
    row=result(m)[x]
    close_body={"request_key":"closed-kiosk-close","location_id":x,"business_date":DAY,
        "expected_revision":0,"expected_evidence_hash":row["review_hash"],
        "confirm_attendance_complete":True,"confirm_expenses_complete":True}
    closed=ok(m.post(P+"/day-result/close",close_body))
    assert closed["snapshot"]["operating_result_cents"]==-1000 and closed["status"]=="confirmed"
    # Late arrival of truthful work evidence is accepted, not erased by declaration.
    ok(term(m,"term-zero-work"))
    ok(work(m,"work-late-zero",x,"koristaja",6,8))
    new=result(m)[x]
    assert new["labour_cents"]==2000 and new["operating_result_cents"]==-3000
    assert new["zero_work_conflict"] and new["change_since_close_cents"]==-2000
    attempt={**close_body,"request_key":"closed-kiosk-close2","expected_revision":1,
             "reason":"late work","expected_evidence_hash":new["review_hash"],"allow_provisional":True}
    assert m.post(P+"/day-result/close",attempt).status_code==409
    withdraw={**body,"status":"withdrawn","expected_revision":1,"reason":"Late work recorded",
              "request_key":"closed-kiosk-withdraw"}
    assert ok(m.post(P+"/zero-work",withdraw))["revision"]==2
    new=result(m)[x];assert not new["zero_work_conflict"] and new["labour_cents"]==2000
    close2=ok(m.post(P+"/day-result/close",{**attempt,"expected_evidence_hash":new["review_hash"]}))
    assert close2["revision"]==2 and close2["snapshot"]["operating_result_cents"]==-3000
    assert m.post(P+"/zero-work",{**body,"expected_revision":2,"request_key":"closed-kiosk-deny"}).status_code==409


def test_zero_work_and_concurrent_actual_attendance_never_hide_wages(people):
    from concurrent.futures import ThreadPoolExecutor
    m,x,_,_=people
    ok(term(m,"term-zero-race"))
    body={"location_id":x,"business_date":DAY,"status":"declared","expected_revision":0,
          "no_allocated_labour":True,"reason":"Synthetic review","request_key":"zero-race-key"}
    with ThreadPoolExecutor(2) as pool:
        a=pool.submit(m.post,P+"/zero-work",body)
        b=pool.submit(work,m,"zero-race-work",x,"kokk",6,8)
        declared,actual=a.result(),b.result()
    assert actual.status_code==201,actual.text
    assert declared.status_code in (201,409),declared.text
    row=result(m)[x]
    assert row["labour_cents"]==2000
    assert row["zero_work_conflict"]==(declared.status_code==201)
    assert not row["zero_work_verified"]


def test_zero_work_foreign_location_and_downgrade_evidence(people,app,database_urls):
    import pytest
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError
    from axar_pos.db import bind_tenant
    m,x,_,foreign=people
    body={"location_id":foreign,"business_date":DAY,"status":"declared","expected_revision":0,
        "no_allocated_labour":True,"reason":"Synthetic review","request_key":"zero-foreign-key"}
    assert m.post(P+"/zero-work",body).status_code==404
    with app.state.request_factory() as s:
        bind_tenant(s,"t-a")
        with pytest.raises(IntegrityError):
            s.execute(text("""INSERT INTO people_zero_work_reviews(id,tenant_id,location_id,business_date,revision,status,no_allocated_labour,reason,request_key,request_hash,created_by,created_at)
                VALUES ('bad-zero','t-a',:loc,'2026-03-10',1,'declared',true,'test','bad-zero','hash','demo','2026-03-10 00:00:00')"""),{"loc":foreign})
            s.commit()
        s.rollback()
    good=ok(m.post(P+"/zero-work",{**body,"location_id":x,"request_key":"zero-own-key"}))
    assert result(m)[x]["zero_work_review"]["id"]==good["id"]
    if database_urls[1]:
        from test_migration_late_cost_shares import _migrate
        with pytest.raises(RuntimeError,match="Zero-work review evidence exists"):
            _migrate(database_urls[1],"0068",down=True)
        assert result(m)[x]["zero_work_verified"]
