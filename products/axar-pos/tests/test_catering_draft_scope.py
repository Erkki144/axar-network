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


def test_a_place_manager_keeps_menus_of_the_own_place(world, shop):
    w, owner = world, shop["adm"]
    l1, l2 = w.ids[("t-a", "L1")], w.ids[("t-a", "L2")]
    pid = next(p["id"] for p in owner.get(P.replace("/catering", "/offers")).json() if p["sku"] == "KOHV")
    ask = lambda key, name, place, **more: {"request_key": key, "expected_revision": 0, "name": name, "location_id": place,
                                            "lines": [{"product_id": pid, "count": 1}], **more}
    whole = owner.post(P + "/menus", ask("menu-whole-1", "Kõigi kohvipaus", None)).json()
    other = owner.post(P + "/menus", ask("menu-other-1", "Teise koha oma", l2)).json()
    mid = w.staff(owner, "Synthetic menu manager", [("manager", l1)], "8892")
    manager = manager_office(shop, w, mid, login="menu-manager")
    own = manager.post(P + "/menus", ask("menu-own-1", "Oma koht", l1))
    assert own.status_code == 201, own.text
    seen = {m["name"]: m["may_change"] for m in manager.get(P + "/menus").json()}
    assert seen == {"Kõigi kohvipaus": False, "Oma koht": True}
    assert manager.post(P + "/menus", ask("menu-own-2", "Kõigile", None)).status_code == 403
    assert manager.post(P + "/menus", ask("menu-own-3", "Teise kohta", l2)).status_code == 403
    assert manager.post(P + "/menus", ask("menu-own-4", "Muudan", l1, menu_id=other["menu_id"]) | {"expected_revision": 1}).status_code == 404
    taken = ask("menu-own-5", "Võtan endale", l1, menu_id=whole["menu_id"]) | {"expected_revision": 1}
    assert manager.post(P + "/menus", taken).status_code == 409
    assert {m["name"] for m in owner.get(P + "/menus").json()} == {"Kõigi kohvipaus", "Oma koht", "Teise koha oma"}


def test_an_offer_is_seen_only_at_its_place_and_company(world, shop):
    from test_catering_offers import ask, said
    w, owner = world, shop["adm"]
    pid = next(p["id"] for p in owner.get(P.replace("/catering", "/offers")).json() if p["sku"] == "KOHV")
    made = []
    for i, loc in enumerate(("L1", "L2"), start=1):
        wh = owner.post("/api/v1/inventory/warehouses", {"location_id": w.ids[("t-a", loc)], "code": f"CO{i}", "name": f"Ladu {loc}"}).json()["id"]
        values = {"warehouse_id": wh, "event_date": "2026-03-20", "guests": 10, "lines": [{"product_id": pid, "count": 1}], "costs": {}}
        e = owner.post(P + "/preview", values).json()["estimate_hash"]
        d = owner.post(P + "/drafts", {"request_key": f"place-draft-{i}", "expected_revision": 0, "title": loc, "preview": values, "estimate_hash": e}).json()
        r = owner.post(P + "/offers", ask(d, key=f"place-offer-{i}"))
        assert r.status_code == 201, r.text
        made.append((d, r.json()))
    manager = manager_office(shop, w, w.staff(owner, "Synthetic offer manager", [("manager", w.ids[("t-a", "L1")])], "8892"), login="offer-manager")
    (own, mine), (other, theirs) = made
    assert manager.get(P + f"/offers/{mine['offer_id']}").status_code == 200
    url = P + f"/offers/{theirs['offer_id']}"
    assert manager.get(url).status_code == 404 and manager.get(url + f"/kitchen?draft_id={other['draft_id']}").status_code == 404
    assert manager.post(url + "/marks", said("sent")).status_code == 404
    assert manager.post(P + "/offers", ask(other, key="place-offer-9")).status_code == 404
    assert manager.post(P + "/offers", ask(own, other, key="place-offer-8")).status_code == 404
    sums = lambda *events: {k: v for k, v in ask(*events).items() if k in ("options", "fees", "advance_bp")}  # noqa: E731
    assert manager.post(P + "/offers/look", sums(own)).status_code == 200
    for wrong in ((other,), (own, other)):                       # the sums while writing are the other place's figures too
        assert manager.post(P + "/offers/look", sums(*wrong)).status_code == 404
    assert manager.get(P + f"/drafts/{other['draft_id']}/offer-start").status_code == 404
    assert owner.post(P + "/offers", ask(own, other, key="place-offer-7")).status_code == 409
