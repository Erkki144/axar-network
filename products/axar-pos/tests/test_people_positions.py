"""F142 configurable job identity and immutable historical labels."""
from test_people_admin import people,term,work,ok,result,DAY,P,ts  # noqa:F401
from conftest import migration_head

def test_position_rename_keeps_frozen_rate_and_shift_history(people):
    m,x,y,_=people
    p=ok(m.post(P+"/positions",{"name":"Kokk","request_key":"job-create-001"}))
    assert m.post(P+"/positions",{"name":"kokk","request_key":"job-create-002"}).status_code==409
    ok(term(m,"term-job-base"))
    rate=ok(m.post(P+"/terms",{"request_key":"job-specific001","staff_id":"people-1","location_id":y,
        "position":"Kokk","position_id":p["id"],"effective_at":ts(0),"kind":"hourly","gross_cents":1000,
        "employer_cost_bp":12500}))
    a=ok(m.post(P+"/work",{"request_key":"work-job-001","staff_id":"people-1","location_id":y,
        "position":"Kokk","position_id":p["id"],"kind":"attendance","status":"approved","starts_at":ts(6),"ends_at":ts(7)}))
    renamed=ok(m.put(P+"/positions/"+p["id"],{"name":"Peakokk","active":True,"expected_revision":1}),200)
    assert renamed["id"]==p["id"]
    b=ok(m.post(P+"/work",{"request_key":"work-job-002","staff_id":"people-1","location_id":y,
        "position":"Peakokk","position_id":p["id"],"kind":"attendance","status":"approved","starts_at":ts(8),"ends_at":ts(9)}))
    assert a["position"]=="Kokk" and b["position"]=="Peakokk"
    assert a["position_id"]==b["position_id"]==p["id"]
    assert a["pay_term_id"]==b["pay_term_id"]==rate["id"]
    rows=ok(m.get(P+"/work",params={"business_date":DAY}),200)
    assert {r["position"] for r in rows}=={"Kokk","Peakokk"}
    assert result(m)[y]["labour_cents"]==2500
    assert m.post(P+"/positions",{"name":"Kokk","request_key":"job-reuse-old"}).status_code==409
    assert m.put(P+"/positions/"+p["id"],{"name":"Uus","active":True,"expected_revision":1}).status_code==409
    ok(m.put(P+"/positions/"+p["id"],{"name":"Peakokk","active":False,"expected_revision":2}),200)
    new={"request_key":"work-job-003","staff_id":"people-1","location_id":y,"position":"Peakokk","position_id":p["id"],
        "kind":"attendance","status":"approved","starts_at":ts(7),"ends_at":ts(8)}
    assert m.post(P+"/work",new).status_code==409
    corrected=ok(m.post(P+"/work",{**new,"request_key":"work-job-edit","position":"Kokk","series_id":a["series_id"],
        "expected_revision":1,"starts_at":ts(6),"ends_at":ts(7),"correction_note":"checked"}))
    assert corrected["position"]=="Kokk" and corrected["pay_term_id"]==rate["id"]


def test_planning_defaults_owner_setting_is_versioned(people):
    m,x,_,_=people
    first=ok(m.get(P+"/planning-settings"),200)
    assert first=={"default_start_minutes":540,"default_duration_minutes":480,"revision":0}
    new={"default_start_minutes":510,"default_duration_minutes":390,"expected_revision":0}
    assert ok(m.put(P+"/planning-settings",new),200)["revision"]==1
    assert m.put(P+"/planning-settings",new).status_code==409
    assert m.put(P+"/planning-settings",{**new,"expected_revision":1,"default_start_minutes":1440}).status_code==422
    assert ok(m.get(P+"/planning-settings"),200)["default_duration_minutes"]==390


def test_populated_upgrade_links_old_names_without_rewriting(people,app,database_urls,clock):
    from datetime import datetime,timezone
    import pytest
    from sqlalchemy import text,select
    from axar_pos.db import migrate
    from axar_pos.models import PeoplePayTerm,PeopleWorkRevision
    from test_migration_late_cost_shares import _migrate
    m,x,_,_=people
    if database_urls[1]:
        _migrate(database_urls[1],"0069",down=True)
        with app.state.admin_engine.connect() as c:
            assert set(c.scalars(text("SELECT version_num FROM alembic_version"))) == {"0069", "0096", "0060"}
    else:
        with app.state.admin_engine.begin() as c:
            for t in ("people_position_links","people_position_aliases","people_planning_settings","people_positions"):
                c.execute(text(f"DROP TABLE {t}"))
    start=datetime(2026,3,10,6,tzinfo=timezone.utc)
    end=datetime(2026,3,10,8,tzinfo=timezone.utc)
    with app.state.session_factory.begin() as s:
        s.add(PeoplePayTerm(id="legacy-job-term",tenant_id="t-a",staff_id="people-1",location_id=x,
            position="Kokk",scope_key=f"{x}:kokk",effective_at=start,kind="hourly",gross_cents=1000,
            employer_cost_bp=12500,request_key="legacy-job-term-key",request_hash="same",created_by="test",created_at=clock()))
        s.flush()
        s.add(PeopleWorkRevision(id="legacy-job-work",tenant_id="t-a",staff_id="people-1",location_id=x,
            position="kokk",series_id="legacy-job-series",revision=1,kind="attendance",status="approved",
            starts_at=start,ends_at=end,unpaid_breaks_json="[]",correction_note="",pay_term_id="legacy-job-term",
            request_key="legacy-job-work-key",request_hash="same",created_by="test",created_at=clock()))
    if database_urls[1]:assert _migrate(database_urls[1],"head")[0]==migration_head()
    else:migrate(app.state.admin_engine)
    t=next(r for r in ok(m.get(P+"/terms"),200) if r["id"]=="legacy-job-term")
    w=next(r for r in ok(m.get(P+"/work",params={"business_date":DAY}),200) if r["id"]=="legacy-job-work")
    assert t["position"]=="Kokk" and w["position"]=="kokk"
    assert t["position_id"]==w["position_id"] and t["position_id"]
    assert t["gross_cents"]==1000 and w["pay_term_id"]==t["id"]
    if database_urls[1]:
        with pytest.raises(RuntimeError,match="Position identity evidence exists"):
            _migrate(database_urls[1],"0069",down=True)


def test_unknown_job_does_not_silently_create_or_fall_back_to_base_rate(people):
    m,x,_,_=people
    ok(term(m,"term-job-typo-base"))
    body={"request_key":"job-typo-work1","staff_id":"people-1","location_id":x,"position":"Teenidaja",
          "kind":"attendance","status":"approved","starts_at":ts(6),"ends_at":ts(7)}
    assert m.post(P+"/work",body).status_code==409
    assert ok(m.get(P+"/positions"),200)==[]
    assert ok(m.get(P+"/work",params={"business_date":DAY}),200)==[]
    p=ok(m.post(P+"/positions",{"name":"Teenindaja","request_key":"job-real-create"}))
    row=ok(m.post(P+"/work",{**body,"request_key":"job-real-work","position":"Teenindaja","position_id":p["id"]}))
    assert row["position_id"]==p["id"] and row["position"]=="Teenindaja"


def test_legacy_conflicting_job_rates_abort_upgrade_without_changing_history(people, app, database_urls, clock):
    from datetime import datetime, timezone
    import pytest
    from sqlalchemy import inspect, text
    from axar_pos.db import migrate
    from axar_pos.models import PeoplePayTerm
    from test_migration_late_cost_shares import _migrate
    _, x, _, _ = people
    if database_urls[1]:
        _migrate(database_urls[1], '0069', down=True)
        with app.state.admin_engine.connect() as c:
            assert set(c.scalars(text('SELECT version_num FROM alembic_version'))) == {'0069', '0096', '0060'}
    else:
        with app.state.admin_engine.begin() as c:
            for table in ('people_position_links','people_position_aliases','people_planning_settings','people_positions'):
                c.execute(text(f'DROP TABLE {table}'))
    start = datetime(2026,3,10,6,tzinfo=timezone.utc)
    with app.state.session_factory.begin() as s:
        # Distinct old textual scope keys can encode the same normalised job.
        for suffix, name, amount in [('a','Kokk',1000),('b','kokk',1200)]:
            s.add(PeoplePayTerm(id=f'legacy-conflict-{suffix}',tenant_id='t-a',staff_id='people-1',location_id=x,
                position=name,scope_key=f'{x}:{name}',effective_at=start,kind='hourly',gross_cents=amount,
                employer_cost_bp=12500,request_key=f'legacy-conflict-{suffix}',request_hash='synthetic',created_by='test',created_at=clock()))
    def history():
        with app.state.admin_engine.connect() as c:
            return list(c.execute(text('SELECT id,position,gross_cents FROM people_pay_terms ORDER BY id')))
    before = history()
    assert before == [('legacy-conflict-a','Kokk',1000),('legacy-conflict-b','kokk',1200)]
    for _ in range(2):
        with pytest.raises(RuntimeError, match='conflicting historic pay terms'):
            if database_urls[1]: _migrate(database_urls[1], 'head')
            else: migrate(app.state.admin_engine)
        assert history() == before
        assert 'people_positions' not in inspect(app.state.admin_engine).get_table_names()
        if database_urls[1]:
            with app.state.admin_engine.connect() as c:
                assert set(c.scalars(text('SELECT version_num FROM alembic_version'))) == {'0069', '0096', '0060'}
