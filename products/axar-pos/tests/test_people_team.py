"""Operational board: all permitted people, locations and jobs, no compensation."""
from datetime import timedelta
from test_auth import world,settings,shop  # noqa:F401
from test_office_places import manager_office
from test_people_punch_store import key,ok
from test_people_portal import plan

A="/api/v1/admin/people"
B=A+"/team-board"

def test_manager_team_board_uses_own_locations_and_no_private_hr_data(world,shop):
    w=world; owner=shop["adm"]
    l1=w.ids[("t-a","L1")];l2=w.ids[("t-a","L2")]
    worker=w.staff(owner,"Synthetic visible worker",[("cashier",l1),("kitchen",l2)],"8951")
    idle=w.staff(owner,"Synthetic unplanned",[("cashier",l1)],"8954")
    other=w.staff(owner,"Synthetic other-only",[("kitchen",l2)],"8952")
    m=w.staff(owner,"Synthetic manager",[("manager",l1)],"8953")
    manager=manager_office(shop,w,m,login="team-manager")
    now=w.clock.at
    first=plan(owner,worker,l1,now,now+timedelta(hours=1),job="Teenindaja")
    plan(owner,worker,l2,now+timedelta(hours=2),now+timedelta(hours=3),job="Kokk")
    plan(owner,other,l2,now,now+timedelta(hours=2),job="Kokk")
    result=ok(manager.get(B),200)
    assert {x["id"] for x in result["locations"]}=={l1}
    assert worker in {x["id"] for x in result["employees"]}
    assert next(x for x in result["employees"] if x["id"]==idle)["assigned_location_ids"]==[l1]
    assert other not in {x["id"] for x in result["employees"]}
    assert {x["location_id"] for x in result["rows"]}=={l1}
    assert any(r["job"]=="Teenindaja" and r["coverage"]=="not_recorded" for r in result["rows"])
    serialized=str(result)
    assert all(field not in serialized for field in ("gross_cents","pay_term","password","email","device_id","correction_note"))
    assert manager.get(B+"?location_id="+str(l2)).status_code==404
    assert manager.get(A+"/terms").status_code==403
    assert manager.get(A+"/work-history/"+first["series_id"]).status_code==403
    h=owner.get(A+"/work-history/"+first["series_id"])
    assert h.status_code==200 and h.headers["cache-control"]=="no-store" and h.json()[0]["revision"]==1
    # Owner sees both locations; staff names are not duplicated by shifts.
    both=ok(owner.get(B),200)
    assert {r["location_id"] for r in both["rows"]}=={l1,l2}
    assert len([r for r in both["employees"] if r["id"]==worker])==1
    device=w.device(owner,loc="L1");till=w.till(device,worker,"8951")
    ok(till.post("/api/v1/people/punches",{"request_key":key(),"kind":"start","plan_revision_id":first["id"]}))
    now_data=ok(manager.get(B),200)
    assert any(r["status"]=="observed_working" and r["staff_id"]==worker for r in now_data["rows"])
    assert any(r.get("coverage")=="observed" for r in now_data["rows"])
    assert till.get(B).status_code==403
