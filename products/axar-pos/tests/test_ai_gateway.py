"""One-provider foundation: actual owner auth and real DB reads, mocked HTTP only."""
import json
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from sqlalchemy import select, func

from axar_pos import ai_gateway, services
from axar_pos.config import Settings
from axar_pos.models import AuthEvent
from test_auth import shop, world, settings, open_drawer  # noqa:F401

BASE="/api/v1/admin/ai"


def configure(cfg,limit=2):
    # Synthetic test value; no real key or external calls.
    cfg.ai_external_enabled=True
    cfg.ai_api_key="not-a-real-credential"
    cfg.ai_model="synthetic-model"
    cfg.ai_daily_attempt_limit=limit


def plan(tool,args):
    return {"tool":tool,"arguments":args}


def ok(response,code=200):
    assert response.status_code==code,response.text
    return response.json()


def test_owner_only_read_matches_recorded_sales_and_missing_costs(shop):
    w=shop["w"]; owner=shop["adm"]; till=shop["till"]
    open_drawer(till,shop["reg"])
    sale=ok(till.sell(shop["reg"]),201)
    day=w.clock().date().isoformat()
    query=plan("sales",{"date_from":day,"date_to":day})
    actual=ok(owner.post(BASE+"/read",query))
    report=ok(owner.get("/api/v1/reports/daily?business_date="+day))
    assert actual["data"]["rows"][0]["net_total_cents"]==report["net_total_cents"]
    assert actual["data"]["rows"][0]["net_revenue_cents"]==report["net_total_cents"]-report["net_vat_cents"]
    assert actual["writes_performed"] is False
    result=ok(owner.post(BASE+"/read",plan("site_result",{"day":day,"location_id":shop["loc"]})))
    assert result["data"]["rows"][0]["labour_cents"] is None
    assert result["data"]["rows"][0]["operating_result_cents"] is None
    assert till.post(BASE+"/read",query).status_code==403
    assert owner.post(BASE+"/read",plan("sales",{"date_from":day,"date_to":day,"tenant_id":"t-b"})).status_code==400
    assert owner.post(BASE+"/read",plan("site_result",{"day":day,"location_id":w.ids[("t-b","L1")]})).status_code==404
    other=w.admin("t-b")
    assert ok(other.post(BASE+"/read",query))["data"]["rows"][0]["net_total_cents"]==0
    assert owner.post(BASE+"/read",plan("unknown",{})).status_code==422
    assert owner.post(BASE+"/read",plan("sales",{"date_from":"2026-01-01","date_to":day})).status_code==400


def test_disabled_and_config_requires_all_explicit_gates(shop,monkeypatch):
    cfg=shop["w"].app.state.settings; owner=shop["adm"]
    calls=[]
    monkeypatch.setattr(ai_gateway,"provider_plan",lambda *a,**k: calls.append(a))
    assert ok(owner.get(BASE+"/status"))["external_enabled"] is False
    assert owner.post(BASE+"/plan",{"question":"Müük täna"}).status_code==503
    cfg.ai_api_key="synthetic"
    cfg.ai_model="test-model"
    cfg.ai_daily_attempt_limit=2
    assert owner.post(BASE+"/plan",{"question":"Müük täna"}).status_code==503
    assert not calls
    assert "synthetic" not in repr(cfg)


def test_mock_openai_only_question_and_schema_and_refuse_invalid_outputs():
    cfg=Settings();configure(cfg)
    seen=[]
    def mock(request):
        payload=json.loads(request.content)
        seen.append(payload)
        assert str(request.url)==ai_gateway.OPENAI_RESPONSES
        assert payload["input"]=="Müük täna" and payload["store"] is False
        assert payload["parallel_tool_calls"] is False and payload["max_output_tokens"]==500
        assert all(t["strict"] and t["parameters"]["additionalProperties"] is False for t in payload["tools"])
        return httpx.Response(200,json={"status":"completed","output":[
            {"type":"function_call","name":"sales","arguments":json.dumps({"date_from":None,"date_to":None})}]})
    selected=ai_gateway.provider_plan(cfg,"Müük täna",transport=httpx.MockTransport(mock))
    assert selected.model_dump()==plan("sales",{"date_from":None,"date_to":None})
    assert len(seen)==1
    for output in [
        [{"type":"function_call","name":"refund","arguments":"{}"}],
        [{"type":"function_call","name":"stock","arguments":json.dumps({"warehouse_id":True,"item_query":None})}],
        [{"type":"function_call","name":"sales","arguments":json.dumps({"date_from":None,"date_to":None,"tenant_id":"t-b"})}],
        [{"type":"message","content":"fake profit 99999"}],
        [{"type":"function_call","name":"sales","arguments":"invalid"}],
    ]:
        transport=httpx.MockTransport(lambda r: httpx.Response(200,json={"status":"completed","output":output}))
        with pytest.raises(ai_gateway.ProviderUnavailable):
            ai_gateway.provider_plan(cfg,"Müük täna",transport=transport)


def test_daily_attempt_limit_real_auth_db_concurrent_and_failed_attempts(shop,monkeypatch):
    w=shop["w"];owner=shop["adm"];cfg=w.app.state.settings
    configure(cfg,2)
    attempts=[]
    def fake(settings,question):
        attempts.append(question)
        # actual separate read/transaction proves provider is not called
        # while holding budget transaction; no vendor call made.
        with w.app.state.session_factory() as s:
            s.scalar(select(func.count(AuthEvent.id)).where(AuthEvent.event==ai_gateway.ATTEMPT))
        if question=="fail":
            raise ai_gateway.ProviderUnavailable("mock failure")
        return ai_gateway.ReadPlan.model_validate(plan("sales",{"date_from":None,"date_to":None}))
    monkeypatch.setattr(ai_gateway,"provider_plan",fake)
    assert shop["till"].post(BASE+"/plan",{"question":"not authorized"}).status_code==403
    assert owner.post(BASE+"/plan",{"question":"   "}).status_code==400
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures=[pool.submit(owner.post,BASE+"/plan",{"question":q}) for q in ["fail","good","good again"]]
        responses=[f.result(timeout=30) for f in futures]
    assert len(attempts)==2
    assert [r.status_code for r in responses].count(429)==1
    assert all(r.status_code in (200,429,503) for r in responses)
    assert owner.post(BASE+"/plan",{"question":"extra"}).status_code==429
    with w.app.state.session_factory() as s:
        rows=list(s.scalars(select(AuthEvent).where(AuthEvent.event==ai_gateway.ATTEMPT)))
        assert len(rows)==2 and all(r.tenant_id=="t-a" for r in rows)
        assert all(r.detail=="provider=openai; purpose=read_plan" for r in rows)


def test_permission_rechecked_even_if_a_form_answer_exists(shop):
    """Old cached answer cannot escape a current non-owner Office scope."""
    from hashlib import sha256
    import uuid
    from axar_pos.models import FormAnswer
    from test_auth import MGR_PW
    w=shop["w"];owner=shop["adm"]
    secret=owner.put(f"/api/v1/admin/staff/{shop['manager']}/credentials",
          {"login":"mart","password":MGR_PW}).json()["totp_secret"]
    manager=w.admin(login="mart",password=MGR_PW,secret=secret)
    path=BASE+"/read"; key=str(uuid.uuid4())
    body=json.dumps(plan("sales",{"date_from":None,"date_to":None}),separators=(",",":")).encode()
    asked=sha256(f"POST {path}?\n".encode()+body).hexdigest()
    with w.app.state.session_factory.begin() as s:
        s.add(FormAnswer(tenant_id="t-a",staff_id=shop["manager"],key=key,
           asked=asked,status=200,answer=json.dumps({"synthetic":"old answer not authorized now"}),created_at=w.clock()))
    r=manager.c.post(path,content=body,headers={**manager.h,"Content-Type":"application/json","X-Form-Key":key})
    assert r.status_code==403,r.text
    assert "old answer" not in r.text


def test_plan_retry_same_form_key_reuses_exact_answer_and_one_billable_attempt(shop,monkeypatch):
    import uuid
    cfg=shop["w"].app.state.settings;configure(cfg,1)
    calls=[]
    def fake(settings,question):
        calls.append(question)
        return ai_gateway.ReadPlan.model_validate(plan("sales",{"date_from":None,"date_to":None}))
    monkeypatch.setattr(ai_gateway,"provider_plan",fake)
    owner=shop["adm"]; key=str(uuid.uuid4()); body={"question":"Müük täna"}
    first=ok(owner.post(BASE+"/plan",body,headers={"X-Form-Key":key}))
    second=ok(owner.post(BASE+"/plan",body,headers={"X-Form-Key":key}))
    assert first==second and len(calls)==1
    assert owner.post(BASE+"/plan",{"question":"different"},headers={"X-Form-Key":key}).status_code==409
    assert owner.post(BASE+"/plan",body,headers={"X-Form-Key":str(uuid.uuid4())}).status_code==429
