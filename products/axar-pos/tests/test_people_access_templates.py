"""Named templates are suggestions, never live or retroactive access grants."""
from test_auth import world,settings,shop  # noqa:F401
from test_office_places import manager_office
from test_people_access import configure
from test_people_punch_store import key,ok
from conftest import migration_head

A="/api/v1/admin/people"
T=A+"/access-templates"

def test_template_apply_is_separate_and_edit_does_not_change_person(world,shop,database_urls):
    w=world;owner=shop["adm"];loc=w.ids[("t-a","L1")]
    mid=w.staff(owner,"Synthetic template user",[("manager",loc)],"8196")
    mgr=manager_office(shop,w,mid,login="template-user")
    draft={"request_key":key(),"name":"  Graafiku   juht ","values":{"team_view":"allow","plan_draft":"allow"}}
    r=ok(owner.post(T,draft));assert r["name"]=="Graafiku juht"
    assert ok(owner.post(T,draft))==r
    assert mgr.get(T).status_code==403
    assert ok(mgr.get(A+"/team-board"),200)["location_permissions"][str(loc)]["plan_draft"] is False
    assert owner.post(T,{"request_key":key(),"name":"graafiku JUHT","values":{}}).status_code==409
    # Deliberate individual policy save (not automatic template association).
    state=ok(configure(owner,mid,[{"location_id":loc,**r["values"]}]),200)
    assert state["locations"][0]["effective"]["plan_draft"] is True
    changed={"request_key":key(),"template_id":r["id"],"expected_revision":r["revision"],
             "name":"Teine mall","active":False,"values":{"team_view":"deny"}}
    amended=ok(owner.post(T,changed));assert amended["revision"]==2 and not amended["active"]
    assert owner.post(T,draft).status_code==409
    assert ok(owner.get(T+"/"+r["id"]+"/history"),200)[1]["name"]=="Graafiku juht"
    assert ok(mgr.get(A+"/team-board"),200)["location_permissions"][str(loc)]["plan_draft"] is True
    assert owner.post(T,{**changed,"request_key":key(),"expected_revision":1}).status_code==409
    if database_urls[1]:
        import pytest
        from sqlalchemy import text
        from test_offline_authority import _migrate
        with pytest.raises(RuntimeError,match="PEOPLE access template evidence"):
            _migrate(database_urls[1],"0094",down=True)
        with w.app.state.admin_engine.connect() as c:
            assert c.scalar(text("select version_num from alembic_version"))==migration_head()
            assert c.scalar(text("select count(*) from people_access_template_revisions"))==2
