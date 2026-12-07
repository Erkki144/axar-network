"""CORE protocol P0-7 (issue #60): budget races.

Many workers call paid models at the same moment. The reservation is taken under a row lock on the single
control row and committed before any byte is sent (gateway.Gateway.call), so the budget can never be
overspent and every cent spent is recorded on exactly one model call. The transport is a slow recorder:
nothing touches the network.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from sqlalchemy import select

from axar_build import gateway
from axar_build.api import create_app
from axar_build.models import Control, ModelCall

from conftest import Api
from test_gateway import full_env, RECORDED

WORKERS = 8


class SlowRecorder:
    """Holds every call open for a moment so the reservations really overlap."""

    def __init__(self):
        self.sent, self.lock = 0, threading.Lock()

    def __call__(self, method, url, headers, body):
        time.sleep(0.05)
        with self.lock:
            self.sent += 1
        return 200, RECORDED["api.anthropic.com"]


def _setup(factory, github, clock, budget_cents):
    c = TestClient(create_app(factory, github, clock, env=full_env()))
    owner, op = Api(c, "dev-owner"), Api(c, "dev-operator")
    key = op.command("Paralleelne töö").json()["key"]
    assert owner.put("/api/control/budget", {"budget_cents": budget_cents}).status_code == 200
    assert owner.post(f"/api/tasks/{key}/approvals", {"gate": "paid_model", "decision": "approved"}).status_code == 201
    return key


def _race(factory, clock, key, transport):
    gw = gateway.Gateway(full_env(), transport)
    barrier = threading.Barrier(WORKERS)

    def one(i):
        barrier.wait()
        with factory() as s:
            try:
                gw.call(s, clock(), f"worker-{i}", "claude",
                        gateway.ModelRequest("implement", "Tee", max_output_tokens=4000), key)
                return "ok"
            except gateway.ModelRefused as e:
                return e.code
            except Exception:                     # noqa: BLE001 - a lock error is a refusal, never a spend
                s.rollback()
                return "db_busy"

    with ThreadPoolExecutor(WORKERS) as pool:
        return list(pool.map(one, range(WORKERS)))


def _ledger(factory):
    with factory() as s:
        rows = list(s.scalars(select(ModelCall).where(ModelCall.model == "claude")))
        return s.get(Control, 1), rows


def test_parallel_paid_calls_never_overspend_the_budget(factory, github, clock):
    # each call reserves 7 cents (worst case) and costs 4: a 20-cent budget fits exactly two reservations
    # at a time; whatever the interleaving, spend stays within budget and equals the recorded calls
    key = _setup(factory, github, clock, 20)
    rec = SlowRecorder()
    results = _race(factory, clock, key, rec)
    control, rows = _ledger(factory)
    ok = results.count("ok")
    assert control.spent_cents <= control.budget_cents == 20
    assert control.spent_cents == sum(r.cost_cents for r in rows if r.status in ("ok", "reserved", "failed"))
    assert ok == rec.sent == len([r for r in rows if r.status == "ok"])
    assert ok >= 1 and set(results) <= {"ok", "budget_exceeded", "db_busy"}
    assert all(r.status in ("ok", "refused") for r in rows)          # nothing left half-reserved


def test_parallel_calls_with_failures_keep_every_reservation(factory, github, clock):
    key = _setup(factory, github, clock, 30)

    class Failing(SlowRecorder):
        def __call__(self, *a):
            super().__call__(*a)
            return 500, {}

    results = _race(factory, clock, key, Failing())
    control, rows = _ledger(factory)
    failed = [r for r in rows if r.status == "failed"]
    assert results.count("call_failed") == len(failed) >= 1
    assert control.spent_cents == 7 * len(failed) <= 30                 # failed calls keep their reservation


def test_kill_switch_wins_a_race_with_a_reservation(factory, github, clock):
    key = _setup(factory, github, clock, 100)
    with factory() as s:                      # the owner pulls the switch between the read and the reservation
        assert gateway._reserve(s, 7) is True
        s.get(Control, 1).stopped = True
        s.commit()
        assert gateway._reserve(s, 7) is False
        s.commit()
        assert s.get(Control, 1, populate_existing=True).spent_cents == 7
