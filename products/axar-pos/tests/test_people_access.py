"""Owner-configured PEOPLE actions scoped to existing employee/location relationships."""
from datetime import timedelta
from test_auth import world,settings,shop  # noqa:F401
from test_office_places import manager_office
from test_people_punch_store import key,ok
from test_people_portal import plan
from conftest import migration_head

A="/api/v1/admin/people"
B=A+"/team-board"

def configure(owner,manager_id,rules,expected=None):
    url="/api/v1/admin/staff/"+manager_id+"/people-access"
    current=ok(owner.get(url),200)
    body={"request_key":key(),"expected_revision":current["revision"],"expected_staff_version":current["staff_version"],"rules":rules,"note":"Synthetic operating authority"}
    if expected is not None:body["expected_revision"]=expected
    return owner.put(url,body)

def test_owner_configures_scoped_manager_view_draft_publish_and_revokes(world,shop,database_urls):
    w=world;owner=shop["adm"];l1=w.ids[("t-a","L1")];l2=w.ids[("t-a","L2")]
    worker=w.staff(owner,"Synthetic two site",[("cashier",l1),("kitchen",l2)],"8126")
    manager_id=w.staff(owner,"Synthetic planner",[("manager",l1),("manager",l2)],"8127")
    manager=manager_office(shop,w,manager_id,login="scope-planner")
    job=ok(owner.post(A+"/positions",{"request_key":key(),"name":"Kokk"}))
    start=w.clock.at+timedelta(hours=1);end=start+timedelta(hours=1)
    body={"request_key":key(),"staff_id":worker,"location_id":l1,"position":"Kokk","position_id":job["id"],
          "kind":"plan","status":"draft","starts_at":start.isoformat(),"ends_at":end.isoformat()}
    url="/api/v1/admin/staff/"+manager_id+"/people-access"
    assert manager.get(url).status_code==403
    assert manager.post(A+"/team-plan",body).status_code==403
    assert {x["id"] for x in ok(manager.get(B),200)["locations"]}=={l1,l2}
    rights=[{"location_id":l1,"team_view":"allow","plan_draft":"allow","plan_publish":"deny"},
            {"location_id":l2,"team_view":"deny"}]
    change=ok(configure(owner,manager_id,rights),200)
    assert change["revision"]==1
    assert {x["id"] for x in ok(manager.get(B),200)["locations"]}=={l1}
    assert manager.get(B+"?location_id="+str(l2)).status_code==404
    first=ok(manager.post(A+"/team-plan",body))
    assert "pay_term_id" not in first
    assert ok(manager.post(A+"/team-plan",body))==first
    approval={**body,"request_key":key(),"series_id":first["series_id"],"expected_revision":1,"status":"approved"}
    assert manager.post(A+"/team-plan",approval).status_code==403
    assert manager.get(A+"/terms").status_code==403
    assert configure(owner,manager_id,rights,expected=0).status_code==409
    # Owner enables only publication at the already permitted location.
    rights[0]["plan_publish"]="allow"
    second=ok(configure(owner,manager_id,rights),200);assert second["revision"]==2
    pub=ok(manager.post(A+"/team-plan",approval))
    assert pub["status"]=="approved"
    assert manager.get(A+"/team-plan/"+pub["series_id"]).json()["revision"]==2
    # Revocation takes effect on the existing authenticated manager session.
    third=ok(configure(owner,manager_id,[{"location_id":l1,"team_view":"allow","plan_draft":"deny"},{"location_id":l2,"team_view":"deny"}]),200)
    assert third["revision"]==3
    assert manager.post(A+"/team-plan",approval).status_code==403
    assert manager.get(A+"/team-plan/"+pub["series_id"]).status_code==403
    assert len(ok(owner.get(url),200)["history"])==3
    assert owner.get(A+"/work-history/"+pub["series_id"]).json()[0]["revision"]==2
    assert manager.get(A+"/work-history/"+pub["series_id"]).status_code==403
    if database_urls[1]:
        import pytest
        from sqlalchemy import text
        from test_offline_authority import _migrate
        with pytest.raises(RuntimeError,match="PEOPLE access decision"):
            _migrate(database_urls[1],"0093",down=True)
        with w.app.state.admin_engine.connect() as c:
            assert c.scalar(text("select version_num from alembic_version"))==migration_head()
            assert c.scalar(text("select count(*) from people_access_revisions"))==3

def test_person_role_change_invalidates_old_delegated_rights(world,shop):
    w=world;owner=shop["adm"];l1=w.ids[("t-a","L1")];l2=w.ids[("t-a","L2")]
    mid=w.staff(owner,"Synthetic mover",[("manager",l1)],"8128")
    manager=manager_office(shop,w,mid,login="scope-mover")
    url="/api/v1/admin/staff/"+mid+"/people-access"
    ok(configure(owner,mid,[{"location_id":l1,"team_view":"allow","plan_draft":"allow"}]),200)
    # Scope is changed through the existing staff-card workflow; the decision
    # history is retained and cannot silently become effective on another site.
    def roles(loc):
        st=next(x for x in owner.get("/api/v1/admin/staff").json() if x["id"]==mid)
        return owner.put("/api/v1/admin/staff/"+mid,{"display_name":st["display_name"],"roles":[{"role":"manager","location_id":loc}],"register_ids":[],"version":st["version"]})
    assert roles(l2).status_code==200
    assert ok(owner.get(url),200)["needs_review"]
    assert ok(manager.get(B),200)["locations"]==[]
    assert roles(l1).status_code==200
    state=ok(owner.get(url),200);assert state["needs_review"] and state["history"][0]["invalidated"]
    assert ok(manager.get(B),200)["locations"]==[]
    assert configure(owner,mid,[{"location_id":l2,"plan_draft":"allow"}]).status_code==400
    assert configure(owner,mid,[{"location_id":l1,"plan_publish":"allow"}]).status_code==400
    assert ok(configure(owner,mid,[{"location_id":l1,"team_view":"allow"}]),200)["needs_review"] is False
    assert {x["id"] for x in ok(manager.get(B),200)["locations"]}=={l1}
