"""Actual failed observation -> corrective action -> recheck -> independent review."""
from datetime import timedelta
from sqlalchemy import text
from test_auth import world,settings,shop  # noqa:F401
from test_people_portal import onboard,PW
from test_safe_registers import prepare,publish_payload,A,P
from test_safe_documents import key

def start(world,shop):
    owner=shop["adm"];sid=shop["cashier"]
    worker,secret=onboard(world,owner,sid,"safe-correction@example.invalid")
    d,draft=prepare(owner,shop["loc"]);day=owner.get(A+"/daily").json()["business_day"]
    p=owner.post(A+"/publications",publish_payload(d,draft,day,sid));assert p.status_code==201,p.text
    plan=p.json()
    r=worker.post(P+"/observations",{"request_key":key(),"publication_id":plan["id"],"expected_hash":plan["hash"],
        "expected_business_day":day,"field_index":0,"temperature_tenths":80})
    assert r.status_code==201,r.text
    return owner,worker,secret,day,r.json()["id"]

def event(sequence,kind,**kwargs):return {"request_key":key(),"expected_sequence":sequence,"kind":kind,**kwargs}

def test_deviation_persists_failed_recheck_then_independent_close(world,shop):
    w=world;owner,worker,secret,day,oid=start(w,shop)
    a=A+"/deviations/"+oid;p=P+"/deviations/"+oid
    with w.app.state.admin_engine.connect() as c:
        moves=c.scalar(text("select count(*) from stock_movements"))
    assert owner.get(a).json()["state"]=="action_required"
    assert worker.get(P+"/deviations").json()["rows"][0]["observation_id"]==oid
    assert worker.post(p,event(0,"recheck",temperature_tenths=40)).status_code==409
    wrong=owner.post(a,event(0,"verify",note="Not yet"));assert wrong.status_code==409
    action=event(0,"action",containment="isolated",note="Synthetic actual action")
    r=worker.post(p,action);assert r.status_code==201,r.text
    assert r.json()["state"]=="recheck_required"
    assert worker.post(p,action).json()==r.json()
    assert worker.post(p,event(0,"action",containment="other",note="Stale")).status_code==409
    r=worker.post(p,event(1,"recheck",temperature_tenths=70))
    assert r.status_code==201,r.text;assert r.json()["state"]=="action_required"
    assert worker.post(p,event(2,"action",containment="process_adjusted",note="Synthetic adjustment")).status_code==201
    r=worker.post(p,event(3,"recheck",temperature_tenths=40));assert r.status_code==201,r.text
    assert r.json()["state"]=="verify_required"
    assert worker.post(p,event(4,"verify",note="Self")).status_code==403
    # Open correction remains actionable across business-day rollover, independent from today's blank checklist.
    w.clock.at+=timedelta(days=1);owner=w.admin()
    from test_auth import Client
    login=w.c.post("/api/v1/people/login",json={"tenant_id":"t-a","email":"safe-correction@example.invalid","password":PW,"totp":w.totp(secret)})
    assert login.status_code==200,login.text
    worker=Client(w.c,login.json()["token"])
    assert worker.get(P+"/deviations").json()["rows"][0]["observation_id"]==oid
    assert owner.get(A+"/daily").json()["plans"][0]["fields"][0]["observation"] is None
    r=owner.post(a,event(4,"verify",note="Synthetic independent review"));assert r.status_code==201,r.text
    out=r.json();assert out["state"]=="reviewed_closed" and out["original"]["value"]==80
    assert [x["kind"] for x in out["events"]]==["action","recheck","action","recheck","verify"]
    assert out["events"][-1]["food_release"]=="not_automatically_authorized"
    assert owner.get(A+"/deviations").json()["rows"]==[]
    assert worker.get(P+"/deviations").json()["rows"]==[]
    old=owner.get(A+"/daily?day="+day).json()["plans"][0]["fields"][0]
    assert old["state"]=="deviation" and old["observation"]["value"]==80
    assert old["deviation"]["state"]=="reviewed_closed"
    with w.app.state.admin_engine.connect() as c:
        assert c.scalar(text("select count(*) from safe_deviation_events"))==5
        assert c.scalar(text("select count(*) from safe_observations"))==1
        assert c.scalar(text("select count(*) from stock_movements"))==moves
    assert w.admin("t-b").get(a).status_code==404

def test_owner_cannot_verify_own_corrective_action(world,shop):
    owner,worker,_,_,oid=start(world,shop);a=A+"/deviations/"+oid;p=P+"/deviations/"+oid
    assert owner.post(a,event(0,"action",containment="isolated",note="My action")).status_code==201
    assert worker.post(p,event(1,"recheck",temperature_tenths=40)).status_code==201
    assert owner.post(a,event(2,"verify",note="My verification")).status_code==403
    assert owner.get(a).json()["state"]=="verify_required"


def test_deviation_event_tenant_and_append_only_pg(world,shop,database_urls):
    if not database_urls[1]:
        import pytest
        pytest.skip("actual PostgreSQL grants/RLS require PostgreSQL")
    import pytest
    from test_postgres import app_conn
    from sqlalchemy.exc import ProgrammingError
    from test_offline_authority import _migrate
    owner,worker,_,_,oid=start(world,shop)
    r=worker.post(P+"/deviations/"+oid,event(0,"action",containment="isolated",note="Synthetic correction"))
    assert r.status_code==201,r.text
    with app_conn(world.app,"t-a") as c:assert c.scalar(text("select count(*) from safe_deviation_events"))==1
    with app_conn(world.app,"t-b") as c:assert c.scalar(text("select count(*) from safe_deviation_events"))==0
    with app_conn(world.app,"t-a") as c,pytest.raises(ProgrammingError,match="permission denied"):
        c.execute(text("DELETE FROM safe_deviation_events"))
    with pytest.raises(RuntimeError,match="SAFE corrective evidence"):
        _migrate(database_urls[1],"0098",down=True)
