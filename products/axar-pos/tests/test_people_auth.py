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
