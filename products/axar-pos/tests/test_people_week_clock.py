"""Plan and clock side by side: one press approves what the person has seen."""
from datetime import timedelta

from test_people_punch_store import P as CLOCK, key, ok, punches, settings, world  # noqa: F401

P = "/api/v1/admin/people"
B = P + "/work-batch"


def test_observed_time_is_approved_in_one_press_and_costs_the_same(punches):  # noqa: F811
    w, owner, sid, l1, _, till, _b = punches
    now = w.clock.at
    ok(owner.post(P + "/terms", {"request_key": key(), "staff_id": sid, "effective_at": (now - timedelta(hours=1)).isoformat(),
                                 "kind": "hourly", "gross_cents": 6000, "employer_cost_bp": 10000}))
    plan = ok(owner.post(P + "/work", {"request_key": key(), "staff_id": sid, "location_id": l1, "position": "Kokk",
        "create_position": True, "kind": "plan", "status": "approved", "starts_at": now.isoformat(),
        "ends_at": (now + timedelta(minutes=6)).isoformat()}))
    ok(till.post(CLOCK, {"request_key": key(), "kind": "start", "plan_revision_id": plan["id"]}))
    w.clock.at += timedelta(minutes=2)
    ok(till.post(CLOCK, {"request_key": key(), "kind": "break_start"}))
    w.clock.at += timedelta(minutes=1)
    ok(till.post(CLOCK, {"request_key": key(), "kind": "break_end"}))
    w.clock.at += timedelta(minutes=3)
    ok(till.post(CLOCK, {"request_key": key(), "kind": "end"}))
    seen = ok(owner.get(P + "/clock-review"), 200)[0]
    item = {"request_key": key(), "source_id": seen["source_id"], "source_hash": seen["source_hash"], "action": "attendance_draft"}
    unsaid = ok(owner.post(P + "/clock-approve", {"items": [item]}))              # a pause nobody has judged is never guessed
    assert unsaid["saved"] == [] and "classify every observed break" in unsaid["refused"][0]["reason"]
    assert ok(owner.get(P + "/clock-review"), 200)[0]["status"] == "unreviewed"   # and nothing half-done is left behind
    item = {**item, "request_key": key(), "breaks_paid": [False]}
    first = ok(owner.post(P + "/clock-approve", {"items": [item]}))
    assert first["saved"][0]["status"] == "approved" and first["refused"] == []
    assert ok(owner.post(P + "/clock-approve", {"items": [item]})) == first
    assert ok(owner.get(P + "/clock-review"), 200)[0]["status"] == "approved"
    day = next(r for r in ok(owner.get(P + "/day-result"), 200)["places"] if r["location_id"] == l1)
    assert (day["paid_seconds"], day["labour_cents"], day["clock_pending_count"]) == (300, 500, 0)
    assert till.post(P + "/clock-approve", {"items": [item]}).status_code in (401, 403)
    assert till.post(B, {"items": []}).status_code in (401, 403)
