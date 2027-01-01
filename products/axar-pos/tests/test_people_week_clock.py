"""Plan and clock side by side: one press approves what the person has seen."""
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

from axar_pos import people_admin as pa
from test_auth import open_drawer, shop  # noqa: F401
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


def two_wait(punches):  # noqa: F811
    """Two people have clocked a whole shift; both wait for the owner."""
    w, owner, sid, l1, _, till, _b = punches
    second = w.staff(owner, "Second worker", [("cashier", l1)], "6172")
    tills = {sid: w.till(till.device, sid, "4829"), second: w.till(w.device(owner, loc="L1", reg="R2", name="Third"), second, "6172")}
    now = w.clock.at
    for who, t in tills.items():
        ok(owner.post(P + "/terms", {"request_key": key(), "staff_id": who, "effective_at": (now - timedelta(hours=1)).isoformat(),
                                     "kind": "hourly", "gross_cents": 6000, "employer_cost_bp": 10000}))
        plan = ok(owner.post(P + "/work", {"request_key": key(), "staff_id": who, "location_id": l1, "position": "Kokk", "create_position": True,
            "kind": "plan", "status": "approved", "starts_at": now.isoformat(), "ends_at": (now + timedelta(minutes=6)).isoformat()}))
        ok(t.post(CLOCK, {"request_key": key(), "kind": "start", "plan_revision_id": plan["id"]}))
    w.clock.at += timedelta(minutes=3)
    for t in tills.values():
        ok(t.post(CLOCK, {"request_key": key(), "kind": "end"}))
    w.clock.at += timedelta(minutes=1)
    items = [{"request_key": key(), "source_id": r["source_id"], "source_hash": r["source_hash"], "action": "attendance_draft"}
             for r in ok(owner.get(P + "/clock-review"), 200)]
    return w, owner, items, tills


@pytest.mark.skipif(not os.environ.get("AXAR_TEST_PG"), reason="needs PostgreSQL")
@pytest.mark.usefixtures("no_gc_pause")
def test_a_worker_clocks_in_and_a_till_sells_while_the_owner_approves(punches, monkeypatch):  # noqa: F811
    w, owner, items, tills = two_wait(punches)
    seller, register = tills[punches[2]], w.ids[("t-a", "L1", "R1")]
    open_drawer(seller, register)
    assert seller.sell(register).status_code == 201
    real, went, n = pa.save_work, threading.Event(), [0]

    def slow(s, *a, **k):
        r = real(s, *a, **k)
        n[0] += 1
        if n[0] == 2:                                                             # the first person is written, not yet committed
            went.set()
            time.sleep(1.5)
        return r
    monkeypatch.setattr(pa, "save_work", slow)
    with ThreadPoolExecutor(2) as pool:
        f = pool.submit(owner.post, P + "/clock-approve", {"items": items})
        assert went.wait(20)
        presses = [pool.submit(t.post, CLOCK, {"request_key": key(), "kind": "start"}) for t in (tills[max(tills)],)]
        began = time.monotonic()
        assert seller.sell(register).status_code == 201
        took = time.monotonic() - began
        out = ok(f.result(40))
        for press in presses:
            ok(press.result(40))
    print(f"SALE while an approval holds the place: {took:.2f} s")
    assert out["refused"] == [] and len(out["saved"]) == 2 and took < 1


def test_a_lost_answer_is_finished_by_the_same_press(punches):  # noqa: F811
    _w, owner, items, _tills = two_wait(punches)
    ok(owner.post(P + "/clock-approve", {"items": items[:1]}))                    # went through, nobody heard
    wrong = {**items[1], "source_hash": "0" * 64}
    again = ok(owner.post(P + "/clock-approve", {"items": [items[0], wrong]}))
    assert [r["index"] for r in again["saved"]] == [0] and [r["index"] for r in again["refused"]] == [1]
    both = ok(owner.post(P + "/clock-approve", {"items": items}))
    assert len(both["saved"]) == 2 and {r["revision"] for r in both["saved"]} == {2}
