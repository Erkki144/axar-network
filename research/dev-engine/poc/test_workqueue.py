"""Run: AXAR_TEST_PG=postgresql://... python -m pytest research/dev-engine/poc -q"""
import os
import threading
import time
import uuid
from datetime import timedelta

import psycopg
import pytest

import workqueue as wq

URL = os.environ.get("AXAR_TEST_PG", "").replace("postgresql+psycopg://", "postgresql://")
pytestmark = pytest.mark.skipif(not URL, reason="needs AXAR_TEST_PG")
LEASE = timedelta(seconds=30)


@pytest.fixture
def db():
    name = "wq_" + uuid.uuid4().hex[:10]
    with psycopg.connect(URL + "/postgres", autocommit=True) as admin:
        admin.execute(f"CREATE DATABASE {name}")
    conns = []

    def connect():
        c = psycopg.connect(f"{URL}/{name}", autocommit=True)
        conns.append(c)
        return c

    c = connect()
    wq.setup(c)
    yield connect
    for x in conns:
        x.close()
    with psycopg.connect(URL + "/postgres", autocommit=True) as admin:
        admin.execute(f"DROP DATABASE {name} WITH (FORCE)")


def test_enqueue_is_idempotent(db):
    c = db()
    assert wq.enqueue(c, "issue-48:refund-limit", "claude/a") == wq.enqueue(c, "issue-48:refund-limit", "claude/a")
    assert c.execute("SELECT count(*) FROM engine_jobs").fetchone()[0] == 1


def test_parallel_workers_never_share_a_job(db):
    c = db()
    for i in range(20):
        wq.enqueue(c, f"t{i}", f"b{i}")
    got, barrier = [], threading.Barrier(8)

    def worker(n):
        conn = db()
        barrier.wait()
        while (cl := wq.claim(conn, f"w{n}", LEASE)) is not None:
            got.append(cl.job_id)

    ts = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(got) == sorted(set(got)) and len(got) == 20


def test_one_writer_per_branch(db):
    c = db()
    wq.enqueue(c, "a", "claude/same")
    wq.enqueue(c, "b", "claude/same")
    first = wq.claim(c, "w1", LEASE)
    assert wq.claim(db(), "w2", LEASE) is None          # second job waits for the branch
    wq.complete(c, first, "ok")
    assert wq.claim(db(), "w2", LEASE).task_key == "b"


def test_crash_recovery_and_fencing(db):
    c1, c2 = db(), db()
    wq.enqueue(c1, "t", "claude/x")
    old = wq.claim(c1, "crashed-session", timedelta(milliseconds=200))
    time.sleep(0.4)                                      # session died, no heartbeat
    new = wq.claim(c2, "fresh-session", LEASE)
    assert (new.job_id, new.fence) == (old.job_id, old.fence + 1)
    with pytest.raises(wq.LostLease):
        wq.complete(c1, old, "late result from the zombie")
    with pytest.raises(wq.LostLease):
        wq.heartbeat(c1, old, LEASE)
    wq.complete(c2, new, "ok")
    assert c1.execute("SELECT state, result FROM engine_jobs").fetchone() == ("done", "ok")


def test_poison_job_stops_after_max_attempts(db):
    c = db()
    wq.enqueue(c, "poison", "claude/p")
    for _ in range(3):
        assert wq.claim(c, "w", timedelta(milliseconds=50)) is not None
        time.sleep(0.1)
    assert wq.claim(c, "w", LEASE) is None
    assert c.execute("SELECT state, attempts FROM engine_jobs").fetchone() == ("failed", 3)


def test_stop_switch_blocks_new_claims_and_lets_running_finish(db):
    c = db()
    wq.enqueue(c, "a", "b1")
    wq.enqueue(c, "b", "b2")
    running = wq.claim(c, "w", LEASE)
    wq.set_stop(c, True)
    with pytest.raises(wq.Stopped):
        wq.claim(db(), "w2", LEASE)
    wq.complete(c, running, "ok")                        # graceful: in-flight work is not lost


def test_paid_budget_defaults_to_zero(db):
    c = db()
    with pytest.raises(wq.BudgetExceeded):
        wq.spend(c, 1)
    c.execute("UPDATE engine_control SET paid_budget_cents=100 WHERE id=1")   # owner's decision

    def spend(_):
        try:
            wq.spend(db(), 30)
            return 1
        except wq.BudgetExceeded:
            return 0
    ts, ok = [], []
    for i in range(8):
        t = threading.Thread(target=lambda: ok.append(spend(0)))
        ts.append(t)
        t.start()
    [t.join() for t in ts]
    assert sum(ok) == 3
    assert c.execute("SELECT paid_spent_cents FROM engine_control").fetchone()[0] == 90
