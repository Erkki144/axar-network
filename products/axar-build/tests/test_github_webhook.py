"""GitHub webhook closes the loop: queue -> HANDOFF -> PR -> CI -> independent review -> owner -> merged.

Payloads are minimal copies of GitHub's documented webhook shapes; no network.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from axar_build import worker
from axar_build.api import create_app
from axar_build.models import AppendOnlyViolation, AuditEvent, CiRun
from conftest import Api

SECRET = "test-webhook-secret"
REPO = "https://github.com/Erkki144/axar-network"


@pytest.fixture
def hook_app(factory, github, clock):
    return create_app(factory, github, clock, env={"AXAR_BUILD_DEV": "1", "AXAR_BUILD_WEBHOOK_SECRET": SECRET})


@pytest.fixture
def hc(hook_app):
    return TestClient(hook_app)


def send(client, event, payload, delivery=None, secret=SECRET):
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post("/api/github/webhook", content=body, headers={
        "X-GitHub-Event": event, "X-GitHub-Delivery": delivery or str(uuid.uuid4()),
        "X-Hub-Signature-256": sig, "Content-Type": "application/json"})


def pr(number=7, branch="claude/axb-0001", sha="a" * 40, action="opened", author="claude-bot", merged=False,
       title="Lisandid"):
    return {"action": action, "pull_request": {
        "number": number, "title": title, "html_url": f"{REPO}/pull/{number}", "user": {"login": author},
        "head": {"ref": branch, "sha": sha}, "merged": merged}}


def suite(number=7, sha="a" * 40, conclusion="success", app="github-actions"):
    return {"action": "completed", "check_suite": {"head_sha": sha, "conclusion": conclusion, "app": {"slug": app},
                                                   "pull_requests": [{"number": number}]}}


def review(number=7, reviewer="erkki", state="approved"):
    return {"action": "submitted", "pull_request": {"number": number},
            "review": {"user": {"login": reviewer}, "state": state}}


def state(api, key="AXB-0001"):
    return api.get(f"/api/tasks/{key}").json()["state"]


def test_full_loop_handoff_pr_ci_review_owner_merge(hc, factory, clock):
    op, owner = Api(hc, "dev-operator"), Api(hc, "dev-owner")
    key = op.command("Lisa kassasse lisandid").json()["key"]
    assert worker.run_once(factory, "mock@ci", clock)["status"] == "done"
    assert state(op) == "HANDOFF" and op.get(f"/api/tasks/{key}").json()["branch"] == "claude/axb-0001"

    assert send(hc, "pull_request", pr()).json() == {"outcome": "ci_check"}
    t = op.get(f"/api/tasks/{key}").json()
    assert t["state"] == "CI_CHECK" and t["pr"]["number"] == 7 and t["pr"]["url"].endswith("/pull/7")

    assert send(hc, "check_suite", suite(app="vercel")).json()["outcome"] == "ignored:not_ci"
    assert send(hc, "check_suite", suite()).json()["outcome"] == "review"
    t = op.get(f"/api/tasks/{key}").json()
    assert t["state"] == "INDEPENDENT_REVIEW" and t["ci"]["conclusion"] == "success"

    assert send(hc, "pull_request_review", review(reviewer="claude-bot")).json()["outcome"] == "ignored:self_review"
    assert state(op) == "INDEPENDENT_REVIEW"
    assert send(hc, "pull_request_review", review()).json()["outcome"] == "human_approval"
    assert state(op) == "HUMAN_APPROVAL"

    owner.post(f"/api/tasks/{key}/approvals", {"gate": "merge", "decision": "approved"})
    assert send(hc, "pull_request", pr(action="closed", merged=True)).json()["outcome"] == "done"
    t = op.get(f"/api/tasks/{key}").json()
    assert t["state"] == "DONE"
    assert [r["conclusion"] for r in t["ci_runs"]] == ["success"]
    changes = [e["detail"]["after"] for e in t["events"] if e["action"] == "task.state"]
    assert changes == ["CI_CHECK", "INDEPENDENT_REVIEW", "HUMAN_APPROVAL", "DONE"]


def test_red_ci_sends_the_task_back_and_stops_after_max_attempts(hc, factory, clock):
    op = Api(hc, "dev-operator")
    op.command("Katkine")
    worker.run_once(factory, "mock@ci", clock)                       # attempt 1 (triage)
    for i, expected in ((1, "ready"), (2, "failed")):
        sha = str(i) * 40
        send(hc, "pull_request", pr(sha=sha, action="opened" if i == 1 else "synchronize"))
        assert state(op) == "CI_CHECK"
        assert send(hc, "check_suite", suite(sha=sha, conclusion="failure")).json()["outcome"] == expected
    assert state(op) == "FAILED"


def test_stale_ci_for_an_old_head_is_ignored(hc, factory, clock):
    op = Api(hc, "dev-operator")
    op.command("Töö")
    send(hc, "pull_request", pr(sha="b" * 40))
    send(hc, "pull_request", pr(sha="c" * 40, action="synchronize"))
    assert send(hc, "check_suite", suite(sha="b" * 40)).json()["outcome"] == "stale"
    assert state(op) == "CI_CHECK"
    assert send(hc, "check_suite", suite(sha="c" * 40)).json()["outcome"] == "review"


def test_duplicate_delivery_bad_signature_and_disabled_webhook(hc, client, factory):
    op = Api(hc, "dev-operator")
    op.command("Töö")
    assert send(hc, "pull_request", pr(), delivery="d-1").json()["outcome"] == "ci_check"
    assert send(hc, "pull_request", pr(action="closed"), delivery="d-1").json()["outcome"] == "duplicate"
    assert state(op) == "CI_CHECK"
    r = send(hc, "pull_request", pr(action="closed"), secret="wrong")
    assert r.status_code == 401 and r.json()["error"] == "bad_signature"
    assert state(op) == "CI_CHECK"
    r = send(client, "ping", {})                                     # app without a secret
    assert r.status_code == 503 and r.json()["error"] == "webhook_disabled"
    with factory() as s:
        assert s.scalar(select(AuditEvent.id).where(AuditEvent.action == "webhook.bad_signature"))


def test_pr_matching_by_title_unknown_pr_and_close_without_merge(hc):
    op = Api(hc, "dev-operator")
    op.command("Esimene")
    op.command("Teine")
    assert send(hc, "pull_request", pr(number=9, branch="feature/x", title="[AXB-0002] teine")).json()[
        "outcome"] == "ci_check"
    assert state(op, "AXB-0002") == "CI_CHECK" and state(op, "AXB-0001") == "READY"
    assert send(hc, "pull_request", pr(number=10, branch="random")).json()["outcome"] == "ignored:no_task"
    assert send(hc, "pull_request", pr(number=11, branch="claude/axb-0002-v2")).json()["outcome"] == "ignored:second_pr"
    assert send(hc, "pull_request", pr(number=9, branch="feature/x", title="[AXB-0002] teine", action="closed")).json()[
        "outcome"] == "cancelled"
    assert state(op, "AXB-0002") == "CANCELLED"


def test_merge_without_recorded_owner_approval_is_flagged(hc, factory):
    op = Api(hc, "dev-operator")
    op.command("Töö")
    send(hc, "pull_request", pr())
    send(hc, "pull_request", pr(action="closed", merged=True))
    t = op.get("/api/tasks/AXB-0001").json()
    assert t["state"] == "DONE"
    assert "merge.without_recorded_approval" in [e["action"] for e in t["events"]]


def test_changes_requested_returns_the_task_and_ci_rows_are_append_only(hc, factory):
    op = Api(hc, "dev-operator")
    op.command("Töö")
    send(hc, "pull_request", pr())
    send(hc, "check_suite", suite())
    assert send(hc, "pull_request_review", review(state="changes_requested")).json()["outcome"] == "ready"
    assert state(op) == "READY"
    with factory() as s:
        row = s.scalars(select(CiRun)).one()
        row.conclusion = "success-ish"
        with pytest.raises(AppendOnlyViolation):
            s.flush()


def test_status_shows_whether_the_webhook_is_configured(hc, viewer):
    assert Api(hc, "dev-viewer").get("/api/status").json()["github"]["webhook"] is True
    assert viewer.get("/api/status").json()["github"]["webhook"] is False
