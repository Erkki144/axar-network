from test_auth import world, settings, MGR_PW  # noqa: F401

P="/api/v1/admin/people"

# Actual server-auth check: only owner can see identifiable compensation.
def test_owner_only_payroll_permissions(world):
    w=world; owner=w.admin()
    loc=w.ids[("t-a","L1")]
    manager=w.staff(owner,"People manager",[("manager",loc)],"8123")
    result=owner.put(f"/api/v1/admin/staff/{manager}/credentials",
              {"login":"people-manager","password":MGR_PW}).json()
    mgr=w.admin(login="people-manager",password=MGR_PW,secret=result["totp_secret"])
    assert owner.get(P+"/terms").status_code==200
    assert mgr.get(P+"/terms").status_code==403
    assert mgr.get(P+"/day-result").status_code==403
    assert owner.get(P+"/week?monday=2026-03-16").status_code==200
    assert mgr.get(P+"/week?monday=2026-03-16").status_code==403
    row={"request_key":"rights-row-1","staff_id":manager,"location_id":loc,"position":"kokk","create_position":True,"kind":"plan",
         "starts_at":"2026-03-16T08:00:00Z","ends_at":"2026-03-16T12:00:00Z"}
    assert mgr.post(P+"/work-batch",{"items":[row]}).status_code==403
    proof={"request_key":"rights-row-2","source_id":"x","source_hash":"0"*64,"action":"attendance_draft"}
    assert mgr.post(P+"/clock-approve",{"items":[proof]}).status_code==403
    # what the working time was for: its cost is the owner's, the hours are divided by whoever runs the place (decision 31.12)
    whole=w.staff(owner,"Whole company manager",[("manager",None)],"8129")
    got=owner.put(f"/api/v1/admin/staff/{whole}/credentials",{"login":"whole-manager","password":MGR_PW}).json()
    everywhere=w.admin(login="whole-manager",password=MGR_PW,secret=got["totp_secret"])
    said={"request_key":"rights-row-3","series_id":"x","work_revision":1,"shares":[]}
    assert owner.get(P+"/work-costs?date_from=2026-03-10").status_code==200
    assert owner.post(P+"/work-shares",said).status_code==404
    for who in (mgr,everywhere):
        assert who.get(P+"/work-costs?date_from=2026-03-10").status_code==403
        assert who.get(P+"/work-hours?date_from=2026-03-10").status_code==200
        assert who.post(P+"/work-shares",said).status_code==404


def _two_places(w, app):
    """Two places with a cook's shift and an event in each, with pay; the manager runs the first one only."""
    from test_people_work_shares import event
    from axar_pos.models import CateringDraft
    owner,x,y=w.admin(),w.ids[("t-a","L1")],w.ids[("t-a","L2")]
    mid=w.staff(owner,"Koha juhataja",[("manager",x)],"8133")
    secret=owner.put(f"/api/v1/admin/staff/{mid}/credentials",{"login":"koha-juht","password":MGR_PW}).json()["totp_secret"]
    shifts={}
    for n,place in enumerate((x,y)):
        sid=w.staff(owner,f"Kokk {n}",[("kitchen",place)],f"814{n}")
        assert owner.post(P+"/terms",{"request_key":f"hours-term-{n}","staff_id":sid,"effective_at":"2026-01-01T00:00:00Z","kind":"hourly",
                                      "gross_cents":1777,"employer_cost_bp":13380}).status_code==201
        r=owner.post(P+"/work",{"request_key":f"hours-work-{n}","staff_id":sid,"location_id":place,"position":"kokk","create_position":n==0,
             "kind":"attendance","status":"approved","starts_at":"2026-03-10T01:00:00Z","ends_at":"2026-03-10T09:00:00Z"})
        assert r.status_code==201,r.text
        shifts[place]=r.json()
    event(app,"t-a","ev-here","Siin")
    event(app,"t-a","ev-there","Salajane pulm")
    with app.state.session_factory.begin() as s:
        from sqlalchemy import update
        s.execute(update(CateringDraft).where(CateringDraft.id=="ev-here").values(location_id=x))
        s.execute(update(CateringDraft).where(CateringDraft.id=="ev-there").values(location_id=y))
    return owner,w.admin(login="koha-juht",password=MGR_PW,secret=secret),mid,x,y,shifts


def _said(key,shift,shares,rev=0):
    return {"request_key":key,"series_id":shift["series_id"],"work_revision":shift["revision"],"expected_revision":rev,"shares":shares}


def test_a_place_manager_divides_the_hours_of_that_place_and_sees_no_pay(world):
    owner,mgr,_mid,x,y,shifts=_two_places(world,world.app)
    look=lambda who: who.get(P+"/work-hours?date_from=2026-03-10").json()  # noqa: E731
    seen=look(mgr)
    assert [r["location_id"] for r in seen["shifts"]]==[x] and [e["draft_id"] for e in seen["events"]]==["ev-here"]
    assert [p["location_id"] for p in seen["places"]]==[x]
    H=3600
    body=_said("hours-said-1",shifts[x],[{"kind":"event","draft_id":"ev-here","activity":"cooking","seconds":6*H},{"kind":"sales_place","location_id":x,"seconds":2*H}])
    first=mgr.post(P+"/work-shares",body)
    assert first.status_code==201 and mgr.post(P+"/work-shares",body).json()==first.json()            # a double press writes once
    result=mgr.get("/api/v1/admin/catering/drafts/ev-here/result")
    [row]=look(mgr)["shifts"]
    assert (row["left_seconds"],row["locked"],len(row["shares"]))==(0,False,2)
    for text in (str(look(mgr)),first.text,*([result.text] if result.status_code==200 else [])):
        for word in ("gross","employer","1777","Salajane","Kokk 1"):
            assert word not in text,(word,text)
    # the owner sees the same hours, and what they cost
    [mine]=[c for c in owner.get(P+"/work-costs?date_from=2026-03-10").json()["carriers"] if c["draft_id"]=="ev-here"]
    assert mine["paid_seconds"]==6*H and mine["employer_cost_cents"]>0
    # another place: not its shift, not its event, not its work
    for n,(shift,shares) in enumerate(((shifts[y],[]),(shifts[x],[{"kind":"event","draft_id":"ev-there","seconds":H}]),
                                       (shifts[x],[{"kind":"production","location_id":y,"seconds":H}]))):
        assert mgr.post(P+"/work-shares",_said(f"hours-bad-{n}",shift,shares,1 if shift is shifts[x] else 0)).status_code==404


def test_what_the_owner_gave_to_another_place_the_manager_neither_reads_nor_undoes(world):
    owner,mgr,_mid,x,_y,shifts=_two_places(world,world.app)
    assert owner.post(P+"/work-shares",_said("hours-own-1",shifts[x],[{"kind":"event","draft_id":"ev-there","seconds":3600}])).status_code==201
    r=mgr.get(P+"/work-hours?date_from=2026-03-10")
    [row]=r.json()["shifts"]
    assert row["locked"] and row["shares"]==[{"kind":"elsewhere","seconds":3600}] and row["left_seconds"]==7*3600
    assert "ev-there" not in r.text and "Salajane" not in r.text
    no=mgr.post(P+"/work-shares",_said("hours-own-2",shifts[x],[],1))
    assert no.status_code==403 and "Salajane" not in no.text
    assert owner.post(P+"/work-shares",_said("hours-own-3",shifts[x],[],1)).status_code==201


def test_a_shift_moved_to_another_place_or_a_right_taken_away_ends_it(world, monkeypatch):
    from axar_pos import people_access
    owner,mgr,_mid,x,y,shifts=_two_places(world,world.app)
    real=people_access.team_scope
    monkeypatch.setattr(people_access,"team_scope",lambda s,who:(set(),{}) if "owner" not in who.roles else real(s,who))   # the owner said: does not see the team
    assert mgr.get(P+"/work-hours?date_from=2026-03-10").json()["shifts"]==[]
    assert mgr.post(P+"/work-shares",_said("hours-no-1",shifts[x],[])).status_code==404
    monkeypatch.undo()
    old=shifts[x]
    moved=owner.post(P+"/work",{"request_key":"hours-move-1","staff_id":old["staff_id"],"location_id":y,"position":"kokk","kind":"attendance","status":"approved",
        "starts_at":"2026-03-10T01:00:00Z","ends_at":"2026-03-10T09:00:00Z","series_id":old["series_id"],"expected_revision":1,"correction_note":"Oli teises kohas"})
    assert moved.status_code==201,moved.text
    assert mgr.post(P+"/work-shares",_said("hours-move-2",{**old,"revision":2},[])).status_code==404


def test_a_session_that_runs_out_meanwhile_stops_the_rest(world, monkeypatch):
    from datetime import timedelta

    from axar_pos import people_week
    w = world
    owner, loc = w.admin(), w.ids[("t-a", "L1")]
    sid = w.staff(owner, "Kokk", [("kitchen", loc)], "8124")
    real, at = people_week._alone, w.clock.at

    def alone(*a):
        out = real(*a)
        w.clock.at = at + timedelta(days=3)
        return out
    monkeypatch.setattr(people_week, "_alone", alone)
    out = owner.post(P + "/work-batch", {"items": [
        {"request_key": f"runs-out-{h}", "staff_id": sid, "location_id": loc, "position": "kokk", "create_position": True, "kind": "plan",
         "starts_at": f"2026-03-16T{h:02d}:00:00Z", "ends_at": f"2026-03-16T{h + 1:02d}:00:00Z"} for h in (8, 10, 12)]}).json()
    assert len(out["saved"]) == 1 and [r["reason"] for r in out["refused"]] == ["your right to do this ended meanwhile"] * 2


def test_an_events_work_shows_its_cost_to_the_owner_alone(world):
    from test_event_result import estimate, event, planned
    from axar_pos.models import CateringDraft
    w=world; owner=w.admin()
    event(w.app,"t-a","ev-rights"); planned(w.app,"t-a","ev-rights",estimate(),2)
    with w.app.state.session_factory() as s:
        here=s.get(CateringDraft,"ev-rights").location_id
    there=next(i for i in (w.ids[("t-a","L1")],w.ids[("t-a","L2")]) if i!=here)
    def manager(name,place):
        sid=w.staff(owner,name,[("manager",place)],{here:"8133",there:"8134",None:"8135"}[place])
        got=owner.put(f"/api/v1/admin/staff/{sid}/credentials",{"login":name.lower(),"password":MGR_PW}).json()
        return w.admin(login=name.lower(),password=MGR_PW,secret=got["totp_secret"])
    path="/api/v1/admin/catering/drafts/ev-rights/result"
    assert owner.get(path).json()["money"] is True and "actual" in owner.get(path).json()
    for who in (manager("Siin",here),manager("Kogu",None)):
        seen=who.get(path); assert seen.status_code==200,seen.text
        assert seen.json()["money"] is False and not {"actual","pay_missing","estimated"} & set(seen.json())
    assert manager("Mujal",there).get(path).status_code==404


def test_only_who_runs_the_place_writes_an_events_costs(world):
    from test_people_work_shares import event
    from test_event_costs import A, take_back, write
    from test_event_result import estimate, planned
    from axar_pos.models import CateringDraft
    w = world
    owner = w.admin()
    event(w.app, "t-a", "ev-rights")
    planned(w.app, "t-a", "ev-rights", estimate(), 2)
    with w.app.state.session_factory() as s:
        here = s.get(CateringDraft, "ev-rights").location_id
    there = next(i for i in (w.ids[("t-a", "L1")], w.ids[("t-a", "L2")]) if i != here)

    def manager(name, place, pin):
        sid = w.staff(owner, name, [("manager", place)], pin)
        got = owner.put(f"/api/v1/admin/staff/{sid}/credentials", {"login": name.lower(), "password": MGR_PW}).json()
        return w.admin(login=name.lower(), password=MGR_PW, secret=got["totp_secret"])
    mine, other = manager("Siin", here, "8133"), manager("Mujal", there, "8134")
    seen = write(mine, "ev-rights", "cost-key-01")
    assert seen["money"] is False and "actual" not in seen and seen["cost_rows"][0]["by"] == "Siin"
    write(other, "ev-rights", "cost-key-02", code=404)
    take_back(other, seen["cost_rows"][0]["entry_id"], code=404)
    write(owner, "ev-rights", "cost-key-01", code=409)                                    # another person's key is not a second press
    assert len(owner.get(f"{A}/drafts/ev-rights/result").json()["cost_rows"]) == 1


def test_only_who_runs_the_place_takes_goods_for_an_event(world):
    from test_people_work_shares import event
    from test_event_result import estimate, planned
    from axar_pos.models import CateringDraft
    w = world
    owner = w.admin()
    planned(w.app, "t-a", event(w.app, "t-a", "ev-goods"), estimate(), 2)
    with w.app.state.session_factory() as s:
        d = s.get(CateringDraft, "ev-goods")
        here, wh = d.location_id, d.warehouse_id
    there = next(i for i in (w.ids[("t-a", "L1")], w.ids[("t-a", "L2")]) if i != here)

    def manager(name, place, pin):
        sid = w.staff(owner, name, [("manager", place)], pin)
        got = owner.put(f"/api/v1/admin/staff/{sid}/credentials", {"login": name.lower(), "password": MGR_PW}).json()
        return w.admin(login=name.lower(), password=MGR_PW, secret=got["totp_secret"])
    mine, other = manager("Siin", here, "8143"), manager("Mujal", there, "8144")
    salt = mine.post("/api/v1/inventory/items", {"sku": "SALT", "name": "Sool", "kind": "ingredient", "uom": "kg"}).json()["id"]
    path = "/api/v1/admin/catering/drafts/ev-goods/goods"
    body = {"request_key": "goods-key-01", "warehouse_id": wh, "seen": 0, "lines": [{"item_id": salt, "qty_micro": 1_000_000}]}
    assert other.post(path, body).status_code == 404
    seen = mine.post(path, body)
    assert seen.status_code == 201, seen.text
    got = seen.json()
    assert got["money"] is False and "actual" not in got and got["goods"]["takes"][0]["by"] == "Siin"
    back = f"/api/v1/admin/catering/goods/{got['goods']['takes'][0]['entry_id']}/back"
    half = {"request_key": "goods-key-02", "seen": 1, "lines": [{"item_id": salt, "qty_micro": 500_000}]}
    assert other.post(back, half).status_code == 404
    till = w.till(w.device(owner), w.staff(owner, "Kati", [("cashier", None), ("kitchen", None)], "8145"), "8145")
    for where, what in ((path, {**body, "request_key": "goods-key-03", "seen": 1}), (back, half)):
        assert till.post(where, what).status_code == 403                                  # who sells or cooks does not book the stock out
    assert owner.post(path, body).status_code == 409                                      # another person's key is not a second press
    assert owner.post(back, half).status_code == 201
