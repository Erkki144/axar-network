"""Actual central authenticated PIN punches; synthetic tests only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import ProgrammingError

from axar_pos.models import PeoplePunchObservation, PeopleWorkRevision, AppendOnlyViolation
from test_auth import world, settings  # noqa:F401
from conftest import migration_head

P="/api/v1/people/punches"
OWNER="/api/v1/admin/people/punches"


def key(): return str(uuid.uuid4())


def ok(r,code=201):
    assert r.status_code==code,r.text
    return r.json()


@pytest.fixture
def punches(world):
    owner=world.admin()
    loc1=world.ids[("t-a","L1")];loc2=world.ids[("t-a","L2")]
    sid=world.staff(owner,"Synthetic two-location worker",[("cashier",loc1),("cashier",loc2)],"4829")
    dev1=world.device(owner,loc="L1",name="Time clock A")
    dev2=world.device(owner,loc="L2",name="Time clock B")
    a=world.till(dev1,sid,"4829"); b=world.till(dev2,sid,"4829")
    return world,owner,sid,loc1,loc2,a,b


def test_authenticated_source_and_exact_retry_hold_never_approve_attendance(punches):
    w,owner,sid,l1,l2,a,b=punches
    assert ok(owner.get(OWNER),200)==[]  # login does not clock in
    req={"request_key":key(),"kind":"start"}
    first=ok(a.post(P,req))
    assert first["staff_id"]==sid and first["location_id"]==l1 and first["state"]=="accepted"
    assert first["recorded_at"]==w.clock().isoformat()
    w.clock.at+=timedelta(seconds=30)
    assert ok(a.post(P,req))==first  # retry returns original instant, not current time
    assert b.post(P,req).status_code==409  # different device/location cannot reuse identity
    bad=ok(b.post(P,{"request_key":key(),"kind":"start"}))
    assert bad["location_id"]==l2 and bad["state"]=="held"
    assert bad["sequence"]==2
    w.clock.at+=timedelta(minutes=1)
    pause=ok(a.post(P,{"request_key":key(),"kind":"break_start"}))
    assert pause["state"]=="accepted"
    w.clock.at+=timedelta(minutes=1)
    end=ok(a.post(P,{"request_key":key(),"kind":"end"}))
    assert end["state"]=="accepted"
    w.clock.at+=timedelta(seconds=1)
    next_place=ok(b.post(P,{"request_key":key(),"kind":"start"}))
    assert next_place["location_id"]==l2 and next_place["state"]=="accepted"
    listed=ok(owner.get(OWNER),200)
    assert len(listed)==5 and [x["sequence"] for x in listed]==list(range(1,6))
    with w.app.state.session_factory() as s:
        assert list(s.scalars(select(PeopleWorkRevision)))==[]  # raw is not attendance or wages
        rows=list(s.scalars(select(PeoplePunchObservation).order_by(PeoplePunchObservation.sequence)))
        assert all(r.session_id and r.device_id for r in rows)
        rows[0].reason="rewritten"
        with pytest.raises(AppendOnlyViolation): s.flush()
        s.rollback()


def test_not_client_time_identity_or_role_and_revoked_device_fails(punches):
    w,owner,sid,l1,l2,a,b=punches
    body={"request_key":key(),"kind":"start"}
    assert owner.post(P,body).status_code==403
    assert a.post(P,{**body,"staff_id":"other","occurred_at":"2020-01-01T01:00:00Z"}).status_code==422
    assert a.post(P,body,headers={"X-Device-Token":b.device}).status_code==401
    first=ok(a.post(P,body))
    other=w.admin("t-b")
    assert ok(other.get(OWNER),200)==[]
    assert a.get(OWNER).status_code==403
    assert a.post(P,{"request_key":key(),"kind":"end","position_id":"foreign"}).status_code==400
    r=owner.post("/api/v1/admin/devices/"+first["device_id"]+"/revoke")
    # revoke endpoint is verified against actual app routes below
    assert r.status_code in (200,204),r.text
    assert a.post(P,{"request_key":key(),"kind":"end"}).status_code==401


def test_two_locations_concurrent_starts_one_accepted_one_held(punches):
    w,owner,sid,l1,l2,a,b=punches
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(c.post,P,{"request_key":key(),"kind":"start"}) for c in (a,b)]
        results=[ok(f.result(timeout=30)) for f in futures]
    assert sorted(x["state"] for x in results)==["accepted","held"]
    rows=ok(owner.get(OWNER),200)
    assert len(rows)==2 and [r["sequence"] for r in rows]==[1,2]
    assert {r["location_id"] for r in rows}=={l1,l2}


def test_punch_migrated_rls_append_only_and_data_bearing_rollback_refused(punches,database_urls):
    if not database_urls[1]:pytest.skip("PostgreSQL grants/migration")
    from test_postgres import app_conn
    from test_offline_authority import _migrate
    w,owner,sid,l1,l2,a,b=punches
    first=ok(a.post(P,{"request_key":key(),"kind":"start"}))
    with app_conn(w.app,"t-a") as c:
        assert c.scalar(text("SELECT count(*) FROM people_punch_observations"))==1
    with app_conn(w.app,"t-b") as c:
        assert c.scalar(text("SELECT count(*) FROM people_punch_observations"))==0
    for sql in ("UPDATE people_punch_observations SET reason='rewritten'","DELETE FROM people_punch_observations"):
        with app_conn(w.app,"t-a") as c, pytest.raises(ProgrammingError,match="permission denied"):
            c.execute(text(sql))
    with pytest.raises(RuntimeError,match="Raw time observations"):
        _migrate(database_urls[1],"0086",down=True)
    with w.app.state.admin_engine.connect() as c:
        assert c.scalar(text("SELECT version_num FROM alembic_version"))==migration_head()
        assert c.scalar(text("SELECT count(*) FROM people_punch_observations"))==1


def test_a_press_and_a_shift_are_told_without_who_or_when(punches):
    """An open week and an open list of working time hear that something changed; a repeated press is no news."""
    import json
    from axar_pos.models import OutboxEvent
    w,owner,sid,l1,l2,a,b=punches
    req={"request_key":key(),"kind":"start"}
    ok(a.post(P,req)); ok(a.post(P,req))
    start=w.clock()+timedelta(days=2)
    ok(owner.post("/api/v1/admin/people/work",{"request_key":key(),"staff_id":sid,"location_id":l2,"position":"Kokk",
        "create_position":True,"kind":"plan","status":"draft","starts_at":start.isoformat(),
        "ends_at":(start+timedelta(hours=4)).isoformat()}))
    with w.app.state.session_factory() as s:
        told=list(s.scalars(select(OutboxEvent).where(OutboxEvent.type=="people.work.changed").order_by(OutboxEvent.recorded_seq)))
        assert [(json.loads(e.payload),e.location_id) for e in told]==[({"kind":"clock"},l1),({"kind":"plan"},l2)]
        assert all(sid not in (e.payload+str(e.aggregate_id)) for e in told)
