"""SAFE publication and actual typed entries on one synthetic business day."""
from datetime import timedelta
from sqlalchemy import text
from test_auth import world,settings,shop  # noqa:F401
from test_people_portal import onboard
from test_safe_documents import BASE, body, key

A="/api/v1/admin/safe"
P="/api/v1/people/safe"

def prepare(owner,loc):
    r=owner.post(BASE,body(loc));assert r.status_code==201,r.text
    data=r.json();d=data["document"];draft=data["draft"]
    fields=[{**f,"frequency":"iga päev","limit_text":"Synthetic reviewed requirement"} for f in draft["fields"]]
    r=owner.post(BASE+"/"+d["id"]+"/draft",{"request_key":key(),"expected_revision":1,"fields":fields})
    assert r.status_code==201,r.text
    return d,r.json()

def publish_payload(d,draft,day,staff):
    return {"request_key":key(),"document_id":d["id"],"expected_revision":draft["revision"],
        "expected_hash":draft["hash"],"effective_day":day,"acknowledged":True,"review_note":"Synthetic qualified review",
        "rules":[{"field_index":0,"assigned_staff_id":staff,"due_minute":60,"min_tenths":20,"max_tenths":60},
                 {"field_index":1,"assigned_staff_id":staff,"due_minute":120,"expected_check":True},
                 {"field_index":2,"assigned_staff_id":staff,"due_minute":180}]}

def test_publish_exact_review_then_employee_records_actual_outcomes(world,shop):
    w=world;owner=shop["adm"];sid=shop["cashier"]
    worker,worker_secret=onboard(w,owner,sid,"safe-worker@example.invalid")
    other,_=onboard(w,owner,shop["cook"],"safe-other@example.invalid")
    d,draft=prepare(owner,shop["loc"])
    day=owner.get(A+"/daily").json()["business_day"]
    payload=publish_payload(d,draft,day,sid)
    assert owner.post(A+"/publications",{**payload,"acknowledged":False}).status_code==422
    assert owner.post(A+"/publications",{**payload,"expected_hash":"0"*64}).status_code==409
    wrong=[{**payload["rules"][0],"assigned_staff_id":w.staff(owner,"Other place",[("cashier",w.ids[("t-a","L2")])],"8825")},*payload["rules"][1:]]
    assert owner.post(A+"/publications",{**payload,"rules":wrong}).status_code==403
    r=owner.post(A+"/publications",payload);assert r.status_code==201,r.text
    plan=r.json();assert plan["source_revision"]==2 and plan["authority_status"]=="recorded_not_verified"
    assert owner.post(A+"/publications",payload).json()==plan
    assert owner.post(A+"/publications",{**payload,"request_key":key()}).status_code==409
    own=worker.get(P+"/daily").json()["plans"];assert len(own)==1 and len(own[0]["fields"])==3
    assert all(f["observation"] is None and f["state"] in ("pending","overdue") for f in own[0]["fields"])
    assert "source_sha256" not in own[0] and "review_note" not in own[0]
    assert other.get(P+"/daily").json()["plans"]==[]
    assert worker.get(BASE).status_code==403
    def measurement(i,**values):
        return {"request_key":key(),"publication_id":plan["id"],"expected_hash":plan["hash"],"expected_business_day":day,"field_index":i,**values}
    wrong=measurement(0,temperature_tenths=80)
    assert other.post(P+"/observations",wrong).status_code==403
    assert worker.post(P+"/observations",measurement(0,check_value=True)).status_code==422
    r=worker.post(P+"/observations",wrong);assert r.status_code==201,r.text
    assert r.json()["outcome"]=="deviation" and r.json()["value"]==80
    assert worker.post(P+"/observations",wrong).json()==r.json()
    assert worker.post(P+"/observations",measurement(0,temperature_tenths=40)).status_code==409
    assert worker.post(P+"/observations",measurement(1,check_value=True)).json()["outcome"]=="pass"
    assert worker.post(P+"/observations",measurement(2,text_value="Synthetic batch A")).json()["outcome"]=="recorded"
    fields=owner.get(A+"/daily").json()["plans"][0]["fields"]
    assert [f["state"] for f in fields]==["deviation","pass","recorded"]
    assert all(f["observation"]["recorded_by"]==sid for f in fields)
    # A new draft is not a new active plan; the exact published labels and actual values stay.
    edited=[{**f,"label":"Later draft"} for f in draft["fields"]]
    r=owner.post(BASE+"/"+d["id"]+"/draft",{"request_key":key(),"expected_revision":2,"fields":edited})
    assert r.status_code==201,r.text
    next_draft=r.json()
    assert owner.get(A+"/daily").json()["plans"][0]["fields"][0]["label"]==draft["fields"][0]["label"]
    # Next business day automatically starts a new blank checklist without rewriting prior evidence.
    w.clock.at+=timedelta(days=1)
    owner=w.admin()
    nxt_result=owner.get(A+"/daily");assert nxt_result.status_code==200,nxt_result.text
    nxt=nxt_result.json()["plans"][0]["fields"]
    assert all(f["observation"] is None for f in nxt)
    assert owner.post(A+"/observations",measurement(0,temperature_tenths=40)).status_code==409
    assert owner.get(A+"/daily?day="+day).json()["plans"][0]["fields"][0]["observation"]["value"]==80
    new_payload=publish_payload(d,next_draft,nxt_result.json()["business_day"],sid)
    published=owner.post(A+"/publications",new_payload);assert published.status_code==201,published.text
    assert owner.post(A+"/observations",measurement(0,temperature_tenths=40)).status_code==409
    assert owner.get(A+"/daily").json()["plans"][0]["fields"][0]["label"]=="Later draft"
    assert owner.get(A+"/daily?day="+day).json()["plans"][0]["fields"][0]["observation"]["value"]==80
    foreign=w.admin("t-b")
    assert foreign.get(A+"/daily").json()["plans"]==[]
    assert foreign.post(A+"/observations",measurement(0,temperature_tenths=40)).status_code==404
    from test_auth import Client
    login=w.c.post("/api/v1/people/login",json={"tenant_id":"t-a","email":"safe-worker@example.invalid",
        "password":"synthetic-worker-password-123","totp":w.totp(worker_secret)})
    assert login.status_code==200,login.text
    worker=Client(w.c,login.json()["token"])
    assert worker.get(P+"/daily").status_code==200
    assert owner.post(f"/api/v1/admin/staff/{sid}/deactivate",{}).status_code==200
    assert worker.get(P+"/daily").status_code==401
    with w.app.state.admin_engine.connect() as c:
        assert c.scalar(text("select count(*) from safe_observations"))==3

def test_publish_draft_limits_and_no_backdated_plan(world,shop):
    owner=shop["adm"];d,draft=prepare(owner,shop["loc"]);day=owner.get(A+"/daily").json()["business_day"]
    payload=publish_payload(d,draft,day,shop["cashier"])
    bad={**payload["rules"][0],"min_tenths":60,"max_tenths":20}
    assert owner.post(A+"/publications",{**payload,"rules":[bad,*payload["rules"][1:]]}).status_code==422
    assert owner.post(A+"/publications",{**payload,"effective_day":"2000-01-01"}).status_code==422
    assert owner.post(A+"/publications",{**payload,"rules":payload["rules"][:1]}).status_code==422
    assert owner.get(A+"/daily").json()["plans"]==[]


def test_safe_operational_db_is_append_only_and_location_scoped(world,shop,database_urls):
    if not database_urls[1]:
        import pytest
        pytest.skip("actual PostgreSQL grants/RLS require PostgreSQL")
    import pytest
    from test_postgres import app_conn
    from sqlalchemy.exc import ProgrammingError
    from test_offline_authority import _migrate
    owner=shop["adm"];d,draft=prepare(owner,shop["loc"]);day=owner.get(A+"/daily").json()["business_day"]
    p=owner.post(A+"/publications",publish_payload(d,draft,day,shop["cashier"]));assert p.status_code==201,p.text
    plan=p.json()
    r=owner.post(A+"/observations",{"request_key":key(),"publication_id":plan["id"],"expected_hash":plan["hash"],
         "expected_business_day":day,"field_index":0,"temperature_tenths":40});assert r.status_code==201,r.text
    for table in ("safe_publications","safe_observations"):
        with app_conn(world.app,"t-a") as c:assert c.scalar(text(f"SELECT count(*) FROM {table}"))==1
        with app_conn(world.app,"t-b") as c:assert c.scalar(text(f"SELECT count(*) FROM {table}"))==0
        with app_conn(world.app,"t-a") as c,pytest.raises(ProgrammingError,match="permission denied"):
            c.execute(text(f"DELETE FROM {table}"))
    with pytest.raises(RuntimeError,match="SAFE operational evidence"):
        _migrate(database_urls[1],"0097",down=True)

def test_owner_records_actual_measurement_without_impersonating_assignee(world,shop):
    owner=shop["adm"];sid=shop["cashier"]
    worker,_=onboard(world,owner,sid,"safe-owner-record@example.invalid")
    d,draft=prepare(owner,shop["loc"]);day=owner.get(A+"/daily").json()["business_day"]
    r=owner.post(A+"/publications",publish_payload(d,draft,day,sid));assert r.status_code==201,r.text
    plan=r.json();measurement={"request_key":key(),"publication_id":plan["id"],"expected_hash":plan["hash"],
        "expected_business_day":day,"field_index":0,"temperature_tenths":40}
    r=owner.post(A+"/observations",measurement);assert r.status_code==201,r.text
    observed=r.json();assert observed["outcome"]=="pass" and observed["value"]==40
    assert observed["recorded_by"]==owner.get("/api/v1/auth/me").json()["staff_id"] and observed["recorded_by"]!=sid
    visible=worker.get(P+"/daily").json()["plans"][0]["fields"][0]["observation"]
    assert visible=={"outcome":"pass","observed_at":observed["observed_at"]}
    assert owner.post(A+"/observations",measurement).json()==observed
    assert worker.post(P+"/observations",{**measurement,"request_key":key()}).status_code==409
    rows=owner.get(A+"/daily").json()["plans"][0]["fields"]
    assert rows[0]["observation"]==observed and rows[0]["assigned_staff_id"]==sid
    with world.app.state.admin_engine.connect() as c:
        assert c.scalar(text("select count(*) from safe_observations"))==1


def test_same_day_plan_replacement_cannot_hide_actual_observations(world,shop):
    """Yesterday's plan remains today's authoritative record once measured."""
    owner=shop["adm"];sid=shop["cashier"]
    d,draft=prepare(owner,shop["loc"])
    day=owner.get(A+"/daily").json()["business_day"]
    r=owner.post(A+"/publications",publish_payload(d,draft,day,sid));assert r.status_code==201,r.text
    plan=r.json()
    world.clock.at+=timedelta(days=1)
    owner=world.admin();today=owner.get(A+"/daily").json()["business_day"]
    measurement={"request_key":key(),"publication_id":plan["id"],"expected_hash":plan["hash"],
        "expected_business_day":today,"field_index":0,"temperature_tenths":80}
    r=owner.post(A+"/observations",measurement);assert r.status_code==201,r.text
    recorded=r.json();assert recorded["outcome"]=="deviation"
    edited=[{**f,"label":"New reviewed label"} for f in draft["fields"]]
    r=owner.post(BASE+"/"+d["id"]+"/draft",{"request_key":key(),"expected_revision":2,"fields":edited})
    assert r.status_code==201,r.text
    next_draft=r.json()
    replacement=publish_payload(d,next_draft,today,sid)
    r=owner.post(A+"/publications",replacement)
    assert r.status_code==409,r.text
    visible=owner.get(A+"/daily").json()["plans"]
    assert len(visible)==1 and visible[0]["id"]==plan["id"]
    assert visible[0]["fields"][0]["observation"]==recorded
    assert owner.post(A+"/observations",measurement).json()==recorded
    from datetime import date
    tomorrow=(date.fromisoformat(today)+timedelta(days=1)).isoformat()
    future=owner.post(A+"/publications",{**replacement,"request_key":key(),"effective_day":tomorrow})
    assert future.status_code==201,future.text
    assert owner.get(A+"/daily").json()["plans"][0]["fields"][0]["observation"]==recorded
    assert owner.get(A+"/daily?day="+tomorrow).json()["plans"][0]["id"]==future.json()["id"]
    world.clock.at+=timedelta(days=1)
    owner=world.admin()
    assert owner.get(A+"/daily").json()["plans"][0]["id"]==future.json()["id"]
    assert owner.get(A+"/daily?day="+today).json()["plans"][0]["fields"][0]["observation"]==recorded
    with world.app.state.admin_engine.connect() as c:
        assert c.scalar(text("select count(*) from safe_observations"))==1
