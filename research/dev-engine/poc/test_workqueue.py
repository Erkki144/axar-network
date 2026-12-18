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
        wq.spend(c, 1, "r0")
    c.execute("UPDATE engine_control SET paid_budget_cents=100 WHERE id=1")   # owner's decision

    def spend(i):
        try:
            wq.spend(db(), 30, f"r{i}")
            return 1
        except wq.BudgetExceeded:
            return 0
    ts, ok = [], []
    for i in range(8):
        t = threading.Thread(target=lambda i=i: ok.append(spend(i)))
        ts.append(t)
        t.start()
    [t.join() for t in ts]
    assert sum(ok) == 3
    assert c.execute("SELECT paid_spent_cents FROM engine_control").fetchone()[0] == 90


# ---- regressions for AION's review 18.12 (#60 comment 7824923054) ----

def test_expired_lease_is_dead_even_without_takeover(db):
    c = db()
    wq.enqueue(c, "t", "claude/e")
    cl = wq.claim(c, "slow", timedelta(milliseconds=150))
    time.sleep(0.3)                                      # nobody took over, but the lease is over
    with pytest.raises(wq.LostLease):
        wq.heartbeat(c, cl, LEASE)
    with pytest.raises(wq.LostLease):
        wq.complete(c, cl, "too late")
    assert c.execute("SELECT state FROM engine_jobs").fetchone()[0] == "running"   # claimable again
    assert wq.claim(db(), "next", LEASE).fence == cl.fence + 1


def test_simultaneous_claims_on_one_branch_give_one_holder_and_no_error(db):
    c = db()
    for i in range(6):
        wq.enqueue(c, f"same{i}", "claude/one-branch")
    got, errors, barrier = [], [], threading.Barrier(8)

    def worker(n):
        conn = db()
        barrier.wait()
        try:
            r = wq.claim(conn, f"w{n}", LEASE)
            if r:
                got.append(r.job_id)
        except Exception as e:  # a UniqueViolation here was the bug
            errors.append(repr(e))

    ts = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert errors == [] and len(got) == 1


def test_spend_needs_a_positive_amount_and_a_reservation_identity(db):
    c = db()
    c.execute("UPDATE engine_control SET paid_budget_cents=100 WHERE id=1")
    for bad in (0, -100, 1.5, True):
        with pytest.raises(ValueError):
            wq.spend(c, bad, "x")
    assert c.execute("SELECT paid_spent_cents FROM engine_control").fetchone()[0] == 0
    with pytest.raises(psycopg.errors.CheckViolation):
        c.execute("UPDATE engine_control SET paid_spent_cents=-1 WHERE id=1")
    wq.spend(c, 40, "call-1")
    wq.spend(c, 40, "call-1")                            # retry of the same reservation: charged once
    assert c.execute("SELECT paid_spent_cents FROM engine_control").fetchone()[0] == 40
    with pytest.raises(wq.Conflict):
        wq.spend(c, 41, "call-1")


def test_a_committed_stop_wins_over_a_claim_waiting_behind_it(db):
    c = db()
    wq.enqueue(c, "a", "b1")
    stopper = db()
    out = []
    with stopper.transaction():
        stopper.execute("UPDATE engine_control SET stopped=true WHERE id=1")
        t = threading.Thread(target=lambda: out.append(_try_claim(db())))
        t.start()
        time.sleep(0.3)                                  # the claim is now waiting on the control row
        assert out == []
    t.join()
    assert out == ["stopped"]
    assert c.execute("SELECT state FROM engine_jobs").fetchone()[0] == "queued"


def _try_claim(conn):
    try:
        return "claimed" if wq.claim(conn, "w", LEASE) else "none"
    except wq.Stopped:
        return "stopped"


def test_publication_is_an_intent_with_cas_and_reconcile(db):
    c = db()
    wq.enqueue(c, "t", "claude/pub")
    cl = wq.claim(c, "w", LEASE)
    op = wq.intend_publish(c, cl, "aaa", "bbb")
    assert wq.intend_publish(c, cl, "aaa", "bbb") == op            # retry: same op, one row
    assert c.execute("SELECT count(*) FROM engine_publications").fetchone()[0] == 1
    assert wq.reconcile(c, op, "aaa") == "intent"                    # push did not land: retry is safe
    assert wq.reconcile(c, op, "bbb") == "published"                 # landed, answer lost: no second push
    assert wq.reconcile(c, op, "zzz") == "published"                 # final
    op2 = wq.intend_publish(c, cl, "bbb", "ccc")
    assert wq.reconcile(c, op2, "someone-else") == "conflict"        # never force over a foreign head
    wq.set_stop(c, True)
    with pytest.raises(wq.Stopped):
        wq.intend_publish(c, cl, "ccc", "ddd")
    wq.set_stop(c, False)
    zombie = wq.Claim(cl.job_id, cl.task_key, cl.branch, cl.fence - 1)
    with pytest.raises(wq.LostLease):
        wq.intend_publish(c, zombie, "ccc", "ddd")


def test_branch_writer_index_holds_even_if_the_claim_code_is_bypassed(db):
    """Second layer: the claim is serialized, but the database itself refuses two running jobs on
    one branch (a buggy or foreign worker writing SQL directly)."""
    c = db()
    wq.enqueue(c, "a", "claude/idx")
    wq.enqueue(c, "b", "claude/idx")
    wq.claim(c, "w", LEASE)
    with pytest.raises(psycopg.errors.UniqueViolation):
        c.execute("UPDATE engine_jobs SET state='running' WHERE task_key='b'")


def test_publication_intent_is_refused_after_the_lease_expired(db):
    c = db()
    wq.enqueue(c, "t", "claude/late")
    cl = wq.claim(c, "w", timedelta(milliseconds=150))
    time.sleep(0.3)
    with pytest.raises(wq.LostLease):
        wq.intend_publish(c, cl, "aaa", "bbb")
    assert c.execute("SELECT count(*) FROM engine_publications").fetchone()[0] == 0
