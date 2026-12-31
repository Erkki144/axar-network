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
    # what the working time was for shows what the work costs
    whole=w.staff(owner,"Whole company manager",[("manager",None)],"8129")
    got=owner.put(f"/api/v1/admin/staff/{whole}/credentials",{"login":"whole-manager","password":MGR_PW}).json()
    everywhere=w.admin(login="whole-manager",password=MGR_PW,secret=got["totp_secret"])
    said={"request_key":"rights-row-3","series_id":"x","work_revision":1,"shares":[]}
    assert owner.get(P+"/work-costs?date_from=2026-03-10").status_code==200
    assert owner.post(P+"/work-shares",said).status_code==404
    for who in (mgr,everywhere):
        assert who.get(P+"/work-costs?date_from=2026-03-10").status_code==403
        assert who.post(P+"/work-shares",said).status_code==403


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
