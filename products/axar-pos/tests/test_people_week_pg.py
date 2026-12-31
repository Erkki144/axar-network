"""A batch and everybody else at the same moment, on PostgreSQL (row locks do not exist on SQLite): nobody is refused by a
deadlock and nobody waits for the whole batch (docs/discovery/people-office.md)."""
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from axar_pos import people_admin as pa
from axar_pos.models import Staff
from test_people_admin import P, ok, people  # noqa: F401

pytestmark = pytest.mark.skipif(not os.environ.get("AXAR_TEST_PG"), reason="needs PostgreSQL")
B = P + "/work-batch"
DONE = {"day": "2026-03-09", "kind": "attendance", "status": "approved"}


def row(key, staff, place, start, end, day="2026-03-16", job="kokk", **more):
    return {"request_key": f"pg-{key}-{staff}", "staff_id": staff, "location_id": place, "position": job, "create_position": True,
            "kind": "plan", "status": "draft", "starts_at": f"{day}T{start}:00Z", "ends_at": f"{day}T{end}:00Z", **more}


def add(app, clock, *ids):
    with app.state.session_factory.begin() as s:
        for i in ids:
            s.add(Staff(id=i, tenant_id="t-a", display_name=i, active=True, created_at=clock()))


def race(monkeypatch, first, second):
    """first() is held for a moment after its first row; second() starts then."""
    real, went = pa.save_work, threading.Event()

    def slow(s, *a, **kw):
        r = real(s, *a, **kw)
        if not went.is_set():
            went.set()
            time.sleep(1)
        return r
    monkeypatch.setattr(pa, "save_work", slow)
    with ThreadPoolExecutor(2) as pool:
        f = pool.submit(first)
        assert went.wait(20)
        g = pool.submit(second)
        return ok(f.result(40)), ok(g.result(40))


@pytest.mark.parametrize("kind", ["attendance", "plan"])
def test_a_batch_against_a_single_save(app, clock, people, monkeypatch, kind):  # noqa: F811
    m, x, *_ = people
    add(app, clock, "people-2")
    ok(m.post(B, {"items": [row("job", "people-1", x, "01:00", "02:00")]}))
    how = DONE if kind == "attendance" else {}
    batch, _one = race(monkeypatch, lambda: m.post(B, {"items": [row("a", s, x, "08:00", "09:00", **how) for s in ("people-1", "people-2")]}),
                       lambda: m.post(P + "/work", row("b", "people-2", x, "10:00", "11:00", **DONE)))
    assert batch["refused"] == []


@pytest.mark.parametrize("jobs,how", [(("kokk", "kokk"), DONE), (("kokk", "koristaja"), {})])
def test_two_batches_in_opposite_order(app, clock, people, monkeypatch, jobs, how):  # noqa: F811
    """Two places from both ends, and two jobs that both batches are the first to name."""
    m, x, y, _ = people
    add(app, clock, "people-2", "people-3", "people-4")
    both = race(monkeypatch,
                lambda: m.post(B, {"items": [row("a", "people-1", x, "08:00", "09:00", job=jobs[0], **how), row("a", "people-3", y, "08:00", "09:00", job=jobs[1], **how)]}),
                lambda: m.post(B, {"items": [row("b", "people-2", y, "08:00", "09:00", job=jobs[1], **how), row("b", "people-4", x, "08:00", "09:00", job=jobs[0], **how)]}))
    assert [out["refused"] for out in both] == [[], []]
    assert len({r["position_id"] for out in both for r in out["saved"]}) == len(set(jobs))


@pytest.mark.usefixtures("no_gc_pause")
def test_a_sale_and_a_save_go_on_during_a_batch_of_300(a, app, clock, people):  # noqa: F811
    m, x, *_ = people
    ids = [f"w-{i:02d}" for i in range(60)]
    add(app, clock, *ids)
    a.open_drawer(100000)
    ok(m.post(B, {"items": [row("job", ids[0], x, "01:00", "02:00")]}))
    assert a.sell([("KOHV", 1)], 250).status_code == 201
    items = [row(h, i, x, f"{h:02d}:00", f"{h:02d}:30", **DONE) for i in ids for h in range(5)]
    with ThreadPoolExecutor(1) as pool:
        began = time.monotonic()
        f = pool.submit(m.post, B, {"items": items})
        took = {"sale": [], "save": []}
        n = 0
        while not f.done() and n < 8:
            time.sleep(.2)
            at = time.monotonic()
            assert a.sell([("KOHV", 1)], 250).status_code == 201
            sold = time.monotonic()
            ok(m.post(P + "/work", row(f"one{n}", ids[-1], x, f"{10 + n}:00", f"{10 + n}:30", **DONE)))
            took["sale"].append(sold - at)
            took["save"].append(time.monotonic() - sold)
            n += 1
        out = ok(f.result(90))
        batch = time.monotonic() - began
    print(f"BATCH 300 rows {batch:.2f} s; meanwhile {n} sales and {n} saves, {took}")
    assert out["refused"] == [] and n >= 3
    # Waiting for the batch would slow every one of them down; one pause of a busy test machine slows down only one.
    for each in took.values():
        assert sorted(each)[len(each) // 2] < .5, took
        assert max(each) < batch / 2, took
