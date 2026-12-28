"""Contract preparation is not a signature, job assignment or payroll posting."""
from datetime import timedelta
import uuid
import pytest
from sqlalchemy import select
from test_auth import world, settings, Client  # noqa:F401
from test_people_portal import onboard
from axar_pos.models import PeopleContractRevision, PeopleContractAcknowledgment, PeoplePayTerm, AppendOnlyViolation

A="/api/v1/admin/people/contracts"
P="/api/v1/people/contracts"

def key():return str(uuid.uuid4())

def draft(st,**kw):
    return dict(request_key=key(),staff_id=st,effective_from="2027-01-01",
                title="Synthetic employment document",terms="Synthetic confidential terms – no real data",**kw)

def ok(r,code=201):
    assert r.status_code==code,r.text
    return r.json()

def transition(owner,r,action="review"):
    body=dict(request_key=key(),series_id=r["series_id"],expected_revision=r["revision"],
              expected_hash=r["content_hash"],action=action)
    return ok(owner.post(A+"/transition",body))

def test_contract_preparation_own_document_and_no_signature_or_pay_change(world):
    w=world; owner=w.admin(); foreign=w.admin("t-b")
    l=w.ids[("t-a","L1")]
    st=w.staff(owner,"Synthetic Employee", [("cashier",l)],"8721")
    other=w.staff(owner,"Other Employee",[("cashier",l)],"8722")
    employee,_=onboard(w,owner,st,"contract-test@example.invalid")
    another,_=onboard(w,owner,other,"another-contract@example.invalid")
    term=ok(owner.post("/api/v1/admin/people/terms",dict(request_key=key(),staff_id=st,
        effective_at=w.clock.at.isoformat(),kind="hourly",gross_cents=1300)))
    body=draft(st,pay_term_id=term["id"])
    initial=ok(owner.post(A,body))
    assert ok(owner.post(A,body))==initial
    assert employee.get(P).json()==[]
    assert another.get(P+"/"+initial["series_id"]).status_code==404
    assert foreign.get(A+"/"+initial["series_id"]).status_code==404
    assert employee.get(A).status_code==403
    assert owner.get(P).status_code==403
    detail=owner.get(A+"/"+initial["series_id"])
    assert detail.status_code==200 and detail.headers["cache-control"]=="no-store"
    assert detail.json()["document"]["pay_term"]["gross_cents"]==1300
    edit=draft(st,series_id=initial["series_id"],expected_revision=1,pay_term_id=term["id"])
    edit["terms"]="Corrected synthetic confidential text"
    revised=ok(owner.post(A,edit))
    assert owner.post(A+"/transition",dict(request_key=key(),series_id=initial["series_id"],
        expected_revision=1,expected_hash=initial["content_hash"],action="review")).status_code==409
    reviewed=transition(owner,revised)
    assert reviewed["state"]=="review" and reviewed["signature_status"]=="not_verified"
    assert revised["content_hash"]==reviewed["content_hash"]
    assert owner.post(A,{**edit,"request_key":key(),"expected_revision":reviewed["revision"]}).status_code==409
    assert len(employee.get(P).json())==1 and another.get(P).json()==[]
    own=ok(employee.get(P+"/"+reviewed["series_id"]),200)
    assert own["document"]["terms"]=="Corrected synthetic confidential text"
    ack=dict(series_id=reviewed["series_id"],revision=reviewed["revision"],content_hash=reviewed["content_hash"])
    assert another.post(P+"/acknowledge",ack).status_code==404
    acknowledged=ok(employee.post(P+"/acknowledge",ack),200)
    assert acknowledged==ok(employee.post(P+"/acknowledge",ack),200)
    assert acknowledged["signature_status"]=="not_verified"
    assert acknowledged["acknowledged_at"]
    history=ok(owner.get(A+"/"+reviewed["series_id"]+"/history"),200)
    assert [r["revision"] for r in history]==[3,2,1]
    historical=ok(owner.get(A+"/"+reviewed["series_id"]+"?revision=1"),200)
    assert historical["document"]["terms"]==body["terms"]
    assert employee.get(A+"/"+reviewed["series_id"]+"/history").status_code==403
    assert foreign.get(A+"/"+reviewed["series_id"]+"/history").status_code==404
    # Prepared amendment linked to the employee's reviewed document only.
    amendment=ok(owner.post(A,draft(st,kind="amendment",parent_series_id=reviewed["series_id"])))
    assert owner.post(A,draft(other,kind="amendment",parent_series_id=reviewed["series_id"])).status_code==400
    assert amendment["state"]=="draft"
    withdrawn=transition(owner,reviewed,"withdraw")
    assert withdrawn["state"]=="withdrawn" and employee.get(P).json()==[]
    assert employee.post(P+"/acknowledge",ack).status_code==409
    with w.app.state.session_factory() as s:
        rows=list(s.scalars(select(PeopleContractRevision).where(PeopleContractRevision.staff_id==st)))
        assert len(rows)==5
        assert all("confidential" not in r.content_enc and r.content_enc.startswith("v1:") for r in rows)
        assert len(list(s.scalars(select(PeopleContractAcknowledgment))))==1
        assert len(list(s.scalars(select(PeoplePayTerm).where(PeoplePayTerm.staff_id==st))))==1
        row=rows[0];row.state="withdrawn" if row.state!="withdrawn" else "draft"
        with pytest.raises(AppendOnlyViolation):s.commit()
        s.rollback()

def test_contract_rejects_bad_link_dates_and_demo_identity(world):
    w=world;owner=w.admin();other=w.admin("t-b")
    st=w.staff(owner,"Synthetic A",[("cashier",w.ids[("t-a","L1")])],"8723")
    foreign=w.staff(other,"Synthetic B",[("cashier",w.ids[("t-b","L1")])],"8724")
    assert owner.post(A,draft(foreign)).status_code==404
    assert owner.post(A,draft(st,effective_until="2026-01-01")).status_code==400
    assert owner.post(A,draft(st,kind="termination")).status_code==400
    term=ok(other.post("/api/v1/admin/people/terms",dict(request_key=key(),staff_id=foreign,
        effective_at=w.clock.at.isoformat(),kind="hourly",gross_cents=1200)))
    assert owner.post(A,draft(st,pay_term_id=term["id"])).status_code==404
