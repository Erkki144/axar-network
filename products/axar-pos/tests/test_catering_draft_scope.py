"""Real synthetic office location manager workflow."""
from test_auth import world, settings, shop  # noqa:F401
from test_office_places import manager_office

P="/api/v1/inventory/catering"

def test_catering_location_manager_sees_only_own_draft(world,shop):
    w=world; owner=shop["adm"]
    pid=next(p["id"] for p in owner.get(P.replace("/catering","/offers")).json() if p["sku"]=="KOHV")
    data=[]
    for i,loc in enumerate(("L1","L2"),start=1):
        site=w.ids[("t-a",loc)]
        wh=owner.post("/api/v1/inventory/warehouses",{"location_id":site,"code":f"CD{i}","name":f"Catering {loc}"})
        assert wh.status_code==201,wh.text
        values={"warehouse_id":wh.json()["id"],"event_date":"2026-03-10","guests":10,
                "lines":[{"product_id":pid,"count":1}],"costs":{}}
        preview=owner.post(P+"/preview",values)
        assert preview.status_code==200,preview.text
        req={"request_key":f"site-draft-{i}","expected_revision":0,"title":loc,
             "preview":values,"estimate_hash":preview.json()["estimate_hash"]}
        saved=owner.post(P+"/drafts",req)
        assert saved.status_code==201,saved.text
        data.append((saved.json(),req))
    mid=w.staff(owner,"Synthetic event manager",[("manager",w.ids[("t-a","L1")])],"8891")
    manager=manager_office(shop,w,mid,login="catering-manager")
    assert [r["draft_id"] for r in manager.get(P+"/drafts").json()]==[data[0][0]["draft_id"]]
    own=data[0][0]["draft_id"];other=data[1][0]["draft_id"]
    assert manager.get(P+f"/drafts/{own}").status_code==200
    assert manager.get(P+f"/drafts/{other}").status_code==404
    assert manager.get(P+f"/drafts/{other}/history").status_code==404
    denied=manager.post(P+"/drafts",{**data[1][1],"request_key":"manager-other-place"})
    assert denied.status_code==403,denied.text
