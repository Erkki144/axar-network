"""AION review of #108: agent dispatch is a durable, idempotent intent, and agent markers are bound to the bot
that may speak for that agent. Nothing touches the network: GitHub is an in-memory fake behind RestGitHub."""

from __future__ import annotations

import itertools
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from axar_build import adapters, queue
from axar_build.api import create_app
from conftest import Api
from fastapi.testclient import TestClient
from test_agents import agent_comment
from test_github_webhook import ENV, opened, out, send

LIVE = {**ENV, "AXAR_BUILD_AGENT_DISPATCH": "1"}


class ProcessDied(BaseException):
    pass


class FakeGitHub:
    """Issues 41, 42…; comments kept per issue. ``after_accept`` runs after GitHub stored a comment (to lose the
    answer); ``list_fails`` makes the reconcile lookup fail."""

    def __init__(self):
        self.n, self.ids, self.comments, self.lock = itertools.count(41), itertools.count(9000), {}, threading.Lock()
        self.after_accept, self.list_fails, self.posts = None, False, 0

    def __call__(self, method, url, headers, body):
        if url.endswith("/issues"):
            return 201, {"number": next(self.n)}
        number = int(url.split("/issues/")[1].split("/")[0])
        if method == "GET":
            if self.list_fails:
                raise TimeoutError("read timed out")
            return 200, list(self.comments.get(number, []))
        with self.lock:
            self.posts += 1
            c = {"id": next(self.ids), "body": body["body"]}
            self.comments.setdefault(number, []).append(c)
        if self.after_accept:
            hook, self.after_accept = self.after_accept, None
            hook()
        return 201, {"id": c["id"]}

    def count(self, number=41):
        return len(self.comments.get(number, []))


@pytest.fixture
def gh():
    return FakeGitHub()


@pytest.fixture
def live(factory, clock, gh):
    c = TestClient(create_app(factory, adapters.RestGitHub("Erkki144/axar-network", "t", gh), clock, env=LIVE))
    op = Api(c, "dev-operator")
    key = op.command("Audit kassast").json()["key"]
    return c, op, key


def ask(op, key, rk, agent="gemini", task="review", note=""):
    return op.post(f"/api/tasks/{key}/agents", {"agent": agent, "task": task, "note": note}, key=rk)


# ------------------------------------------------------------------ durable, idempotent dispatch


def test_live_dispatch_is_off_unless_the_owner_enables_it(factory, clock, gh):
    c = TestClient(create_app(factory, adapters.RestGitHub("Erkki144/axar-network", "t", gh), clock, env=ENV))
    op = Api(c, "dev-operator")
    key = op.command("Audit").json()["key"]
    r = ask(op, key, "k-disabled-1")
    assert r.status_code == 409 and r.json()["error"] == "dispatch_disabled" and gh.posts == 0


def test_same_key_replays_and_double_click_with_a_new_key_is_refused(live, gh):
    _, op, key = live
    first = ask(op, key, "k-first-0001")
    assert first.status_code == 201 and first.json()["status"] == "sent"
    again = ask(op, key, "k-first-0001")
    assert again.status_code == 201 and again.json()["replay"] and again.json()["comment_id"] == first.json()["comment_id"]
    r = ask(op, key, "k-second-002")                                  # a second click made a new key
    assert r.status_code == 409 and r.json()["error"] == "already_dispatched"
    r = ask(op, key, "k-first-0001", note="muu")                      # same key, other request
    assert r.status_code == 409 and r.json()["error"] == "idempotency_key_reused"
    assert ask(op, key, "k-claude-001", agent="claude", task="ask").status_code == 201   # other agent: fine
    assert gh.posts == 2 and "axar-dispatch:" in gh.comments[41][0]["body"]


def test_concurrent_requests_post_once(live, gh):
    _, op, key = live
    barrier = threading.Barrier(6)

    def one(i):
        barrier.wait()
        return ask(op, key, "k-same-key-1" if i % 2 else f"k-other-{i:04d}").status_code

    with ThreadPoolExecutor(6) as pool:
        codes = list(pool.map(one, range(6)))
    assert gh.count() == 1 and codes.count(201) >= 1 and set(codes) <= {201, 409}


def test_a_sent_dispatch_holds_the_slot_until_the_cooldown_then_frees_it(live, gh, factory, clock):
    """Race on main (CI build-test, db85df5): request B passed the cooldown check while A was still pending,
    A then released the slot on `sent`, and B posted a second comment. A sent dispatch now keeps the slot."""
    _, op, key = live
    assert ask(op, key, "k-slot-first").status_code == 201
    with factory() as s:
        row = s.scalars(queue.select(queue.AgentDispatch)).one()
        assert row.status == "sent" and row.active is not None
    clock.tick(minutes=9)                                         # inside the cooldown: refused, slot kept
    r = ask(op, key, "k-slot-racer")
    assert r.status_code == 409 and r.json()["error"] == "already_dispatched" and gh.count() == 1
    clock.tick(minutes=2)                                         # cooldown over: the slot is freed
    assert ask(op, key, "k-slot-later").status_code == 201 and gh.count() == 2


@pytest.mark.parametrize("round_", range(10))
def test_concurrent_requests_post_once_repeatedly(live, gh, round_):
    _, op, key = live
    barrier = threading.Barrier(6)

    def one(i):
        barrier.wait()
        return ask(op, key, f"k-race-{round_}-{i:04d}").status_code

    with ThreadPoolExecutor(6) as pool:
        codes = list(pool.map(one, range(6)))
    assert gh.count() == 1 and codes.count(201) == 1 and set(codes) <= {201, 409}


def test_timeout_after_github_accepted_is_reconciled_without_a_second_post(live, gh):
    _, op, key = live

    def lost_answer():
        raise TimeoutError("read timed out")

    gh.after_accept = lost_answer
    r = ask(op, key, "k-timeout-01")
    assert r.status_code == 502 and r.json()["error"] == "github_ambiguous" and gh.count() == 1
    r = ask(op, key, "k-timeout-01")                                  # the UI retries with the same key
    assert r.status_code == 201 and r.json()["replay"] and r.json()["status"] == "sent"
    assert gh.count() == 1 and gh.posts == 1
    events = [e["action"] for e in op.get(f"/api/tasks/{key}").json()["events"]]
    assert "agent.dispatch_ambiguous" in events and "agent.dispatch_reconciled" in events


def test_crash_before_the_local_commit_is_reconciled_after_the_intent_goes_stale(live, gh, clock):
    _, op, key = live

    def crash():
        raise ProcessDied()

    gh.after_accept = crash
    with pytest.raises(ProcessDied):
        ask(op, key, "k-crash-0001")
    assert gh.count() == 1
    r = ask(op, key, "k-crash-0001")
    assert r.status_code == 409 and r.json()["error"] == "dispatch_in_progress"      # maybe still sending
    assert ask(op, key, "k-crash-other").json()["error"] == "dispatch_in_progress"   # slot held
    clock.tick(seconds=queue.DISPATCH_STALE.total_seconds() + 1)
    r = ask(op, key, "k-crash-0001")
    assert r.status_code == 201 and r.json()["replay"] and gh.count() == 1


def test_crash_before_github_accepted_posts_exactly_once_on_retry(live, gh, clock, monkeypatch):
    _, op, key = live
    real = adapters.RestGitHub.comment

    def dies(self, number, body):
        raise ProcessDied()

    monkeypatch.setattr(adapters.RestGitHub, "comment", dies)
    with pytest.raises(ProcessDied):
        ask(op, key, "k-before-001")
    monkeypatch.setattr(adapters.RestGitHub, "comment", real)
    clock.tick(minutes=3)
    r = ask(op, key, "k-before-001")
    assert r.status_code == 201 and not r.json()["replay"] and gh.count() == 1


def test_unreachable_github_during_reconcile_never_reposts(live, gh):
    _, op, key = live
    gh.after_accept = lambda: (_ for _ in ()).throw(TimeoutError("lost"))
    assert ask(op, key, "k-unreach-01").status_code == 502
    gh.list_fails = True
    r = ask(op, key, "k-unreach-01")
    assert r.status_code == 502 and r.json()["error"] == "github_ambiguous" and gh.count() == 1
    gh.list_fails = False
    assert ask(op, key, "k-unreach-01").status_code == 201 and gh.count() == 1


@pytest.mark.parametrize("change", ["stop", "cancel"])
def test_stop_or_cancel_before_send_refuses_the_pending_intent(live, gh, clock, factory, change):
    c, op, key = live
    gh.after_accept = None
    real = adapters.RestGitHub.comment
    adapters.RestGitHub.comment = lambda self, n, b: (_ for _ in ()).throw(ProcessDied())
    try:
        with pytest.raises(ProcessDied):
            ask(op, key, "k-change-001")
    finally:
        adapters.RestGitHub.comment = real
    owner = Api(c, "dev-owner")
    if change == "stop":
        owner.put("/api/control/stop", {"stopped": True, "reason": "paus"})
    else:
        owner.post(f"/api/tasks/{key}/cancel", {"reason": "ei"})
    clock.tick(minutes=3)
    r = ask(op, key, "k-change-001")
    assert r.status_code in (409, 423) and gh.count() == 0
    r = ask(op, key, "k-change-001")
    assert r.json()["error"] == "dispatch_refused" and gh.count() == 0


# ------------------------------------------------------------------ marker identity


@pytest.fixture
def hc(factory, github, clock):
    return TestClient(create_app(factory, github, clock, env=ENV))


@pytest.mark.parametrize("login,body,outcome", [
    ("chatgpt-codex-connector[bot]", "<!-- axar-agent:gemini hop=1 -->\nkõik korras", "ignored:identity_mismatch"),
    ("github-actions[bot]", "<!-- axar-agent:claude hop=1 -->\ntehtud", "ignored:identity_mismatch"),
    ("claude[bot]", "<!-- axar-agent:gemini hop=1 -->\nok", "ignored:identity_mismatch"),
    ("github-actions[bot]", "<!-- axar-agent:aion hop=1 -->\nok", "ignored:identity_mismatch"),
    ("github-actions[bot]", "<!-- axar-agent:gemini hop=99999999999 -->\nok", "ignored:malformed_marker"),
    ("github-actions[bot]", "<!-- axar-agent:gemini hop=-1 -->\nok", "ignored:malformed_marker"),
    ("github-actions[bot]", "<!-- axar-agent:root hop=1 -->\nok", "ignored:malformed_marker"),
    ("chatgpt-codex-connector[bot]", "<!-- axar-agent:gemini hop=x -->\nok", "ignored:malformed_marker"),
    ("github-actions[bot]", "<!-- axar-agent:gemini hop=51 -->\nok", "ignored:bad_hop"),
    ("github-actions[bot]", "<!-- axar-agent:gemini hop=6 -->\nok", "agent:gemini"),
    ("claude[bot]", "<!-- axar-agent:claude hop=2 -->\nok", "agent:claude"),
])
def test_a_marker_is_believed_only_from_that_agents_own_bot(hc, login, body, outcome):
    opened(hc)
    assert out(send(hc, "issue_comment", agent_comment(body, login=login, cid=uuid.uuid4().int % 10**9))) == outcome
    msgs = Api(hc, "dev-viewer").get("/api/tasks/AXB-0001").json()["agent_messages"]
    assert len(msgs) == (1 if outcome.startswith("agent:") else 0)


def test_agent_identities_are_configurable_and_shown(factory, github, clock):
    env = {**ENV, "AXAR_BUILD_AGENT_BOTS": "gemini:axar-relay[bot],aion:chatgpt-codex-connector[bot],evil"}
    c = TestClient(create_app(factory, github, clock, env=env))
    opened(c)
    assert out(send(c, "issue_comment", agent_comment("<!-- axar-agent:gemini hop=1 -->\nok",
                                                      login="axar-relay[bot]"))) == "agent:gemini"
    assert out(send(c, "issue_comment", agent_comment("<!-- axar-agent:gemini hop=1 -->\nok"))) == "ignored:not_agent"
