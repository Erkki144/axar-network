"""Control center <-> agent relay: send a task to Gemini/Claude from the control center (a `/gemini …` comment on
the task's GitHub thread) and record the agents' answers that come back through the webhook."""

from __future__ import annotations

import itertools
import uuid

import pytest
from axar_build import adapters
from axar_build.api import create_app
from conftest import Api
from fastapi.testclient import TestClient
from test_github_webhook import ENV, URL, opened, out, send

_cid = itertools.count(5000)


def rk() -> str:
    return str(uuid.uuid4())


class LiveRecorder:
    """A RestGitHub transport double: issues get numbers 41, 42…; comments are recorded."""
    def __init__(self):
        self.calls, self.n = [], itertools.count(41)

    def __call__(self, method, url, headers, body):
        self.calls.append((url, body))
        if url.endswith("/issues"):
            return 201, {"number": next(self.n)}
        return 201, {"id": next(_cid)}


def agent_comment(body, number=7, login="github-actions[bot]", cid=None, action="created"):
    return {"action": action, "issue": {"number": number},
            "comment": {"id": cid or next(_cid), "body": body, "user": {"login": login},
                        "html_url": f"{URL}/issues/{number}#c"}}


GEMINI = "<!-- axar-agent:gemini hop=1 -->\n**Gemini** · `review`\n\nLeidsin vea failis auth.py:12.\nHANDOFF: claude paranda auth.py"


@pytest.fixture
def hc(factory, github, clock):
    return TestClient(create_app(factory, github, clock, env=ENV))


def test_send_to_agent_posts_a_relay_command_on_the_pr(hc, github):
    opened(hc)                                               # AXB-0001 linked to PR #7
    op = Api(hc, "dev-operator")
    r = op.post("/api/tasks/AXB-0001/agents", {"agent": "gemini", "task": "review", "note": "vaata raha"}, key=rk())
    assert r.status_code == 201 and r.json()["on"] == 7 and r.json()["mode"] == "dry_run"
    sent = github.sent[-1]
    assert sent["comment_on"] == 7 and sent["body"].startswith("/gemini review vaata raha")
    events = [e["action"] for e in op.get("/api/tasks/AXB-0001").json()["events"]]
    assert "agent.dispatched" in events


def test_live_mapper_posts_the_comment_on_the_mapped_issue_and_redacts(factory, clock):
    rec = LiveRecorder()
    mapper = adapters.RestGitHub("Erkki144/axar-network", "t", rec)
    c = TestClient(create_app(factory, mapper, clock, env={**ENV, "AXAR_BUILD_AGENT_DISPATCH": "1"}))
    op = Api(c, "dev-operator")
    key = op.command("Audit kassast").json()["key"]
    secret = "ghp_" + "z" * 30
    r = op.post(f"/api/tasks/{key}/agents", {"agent": "claude", "task": "ask", "note": f"võti {secret} paranda"}, key=rk())
    assert r.status_code == 201 and r.json()["on"] == 41 and r.json()["mode"] == "live"
    url, body = rec.calls[-1]
    assert url.endswith("/issues/41/comments") and body["body"].startswith("/claude ask")
    assert secret not in body["body"]


def test_kill_switch_viewer_and_terminal_tasks_cannot_dispatch(hc):
    opened(hc)
    owner, viewer = Api(hc, "dev-owner"), Api(hc, "dev-viewer")
    assert viewer.post("/api/tasks/AXB-0001/agents", {"agent": "gemini"}, key=rk()).status_code == 403
    owner.put("/api/control/stop", {"stopped": True, "reason": "paus"})
    assert owner.post("/api/tasks/AXB-0001/agents", {"agent": "gemini"}, key=rk()).status_code == 423
    owner.put("/api/control/stop", {"stopped": False})
    owner.post("/api/tasks/AXB-0001/cancel", {"reason": "ei"})
    assert owner.post("/api/tasks/AXB-0001/agents", {"agent": "gemini"}, key=rk()).status_code == 409


def test_agent_answer_is_recorded_with_handoff_and_heartbeat_but_never_moves_the_task(hc):
    opened(hc)
    viewer = Api(hc, "dev-viewer")
    before = viewer.get("/api/tasks/AXB-0001").json()["state"]
    assert out(send(hc, "issue_comment", agent_comment(GEMINI))) == "agent:gemini"
    t = viewer.get("/api/tasks/AXB-0001").json()
    assert t["state"] == before
    m = t["agent_messages"][0]
    assert (m["agent"], m["hop"], m["handoff_to"], m["handoff_note"]) == ("gemini", 1, "claude", "paranda auth.py")
    assert "axar-agent" not in m["excerpt"] and "auth.py:12" in m["excerpt"]
    workers = {w["worker_id"]: w for w in viewer.get("/api/status").json()["workers"]}
    assert workers["agent:gemini"]["task"] == "AXB-0001" and workers["agent:gemini"]["alive"]


def test_codex_review_counts_as_aion_and_owner_handoff_is_flagged(hc):
    opened(hc)
    assert out(send(hc, "issue_comment", agent_comment("Codex review: 1 issue", login="chatgpt-codex-connector[bot]"))
               ) == "agent:aion"
    body = "<!-- axar-agent:claude hop=2 -->\ntehtud #9\nHANDOFF: owner kinnita merge"
    assert out(send(hc, "issue_comment", agent_comment(body, login="claude[bot]"))) == "agent:claude"
    t = Api(hc, "dev-viewer").get("/api/tasks/AXB-0001").json()
    assert [m["agent"] for m in t["agent_messages"]] == ["aion", "claude"]
    assert "agent.needs_owner" in [e["action"] for e in t["events"]]


def test_people_forged_markers_unlinked_threads_and_redeliveries_are_ignored(hc):
    opened(hc)
    assert out(send(hc, "issue_comment", agent_comment(GEMINI, login="mallory"))) == "ignored:not_agent"
    assert out(send(hc, "issue_comment", agent_comment("tavaline töövoo logi"))) == "ignored:not_agent"
    assert out(send(hc, "issue_comment", agent_comment(GEMINI, number=999))) == "ignored:unlinked"
    assert out(send(hc, "issue_comment", agent_comment(GEMINI, action="edited"))) == "ignored:action"
    c = agent_comment(GEMINI)
    assert out(send(hc, "issue_comment", c)) == "agent:gemini"
    assert out(send(hc, "issue_comment", c)) == "duplicate"           # same comment id, new delivery
    assert out(send(hc, "issue_comment", c, repo="evil/fork")) == "ignored:foreign_repo"
    assert len(Api(hc, "dev-viewer").get("/api/tasks/AXB-0001").json()["agent_messages"]) == 1


def test_secrets_in_agent_answers_are_redacted(hc):
    opened(hc)
    key = "AIza" + "q" * 35
    send(hc, "issue_comment", agent_comment(f"<!-- axar-agent:gemini hop=1 -->\nleidsin {key}"))
    assert key not in str(Api(hc, "dev-viewer").get("/api/tasks/AXB-0001").json())
