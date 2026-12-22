"""GitHub webhook closes the loop queue -> HANDOFF -> PR -> CI -> independent review -> owner -> merged.

AION review 07.12: required checks are aggregated per exact SHA, order does not matter, stale or
unauthorised reviews never advance a task, an unapproved merge is quarantined, and only the configured
repository and base branch count. Payloads are minimal copies of GitHub's webhook shapes; no network.
"""

from __future__ import annotations

import hashlib
import hmac
import itertools
import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from axar_build import worker
from axar_build.api import create_app
from axar_build.models import AppendOnlyViolation, AuditEvent, CheckResult
from conftest import Api

SECRET = "test-webhook-secret"
REPO = "Erkki144/axar-network"
URL = f"https://github.com/{REPO}"
REQUIRED = ("build-test", "build-e2e", "secret-scan")
ENV = {"AXAR_BUILD_DEV": "1", "AXAR_BUILD_WEBHOOK_SECRET": SECRET, "AXAR_BUILD_GITHUB_REPO": REPO,
       "AXAR_BUILD_REQUIRED_CHECKS": ",".join(REQUIRED), "AXAR_BUILD_REVIEWERS": "erkki,aion-bot"}
SHA1, SHA2 = "a" * 40, "b" * 40
_ids = itertools.count(1000)
_clock = itertools.count(1)


def ts():
    """Monotonic GitHub-style timestamps (12:00:01Z, 12:00:02Z, ...), like real deliveries in order."""
    from datetime import datetime, timedelta
    return (datetime(2026, 12, 7, 12, 0) + timedelta(seconds=next(_clock))).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def hc(factory, github, clock):
    return TestClient(create_app(factory, github, clock, env=ENV))


def send(client, event, payload, delivery=None, secret=SECRET, repo=REPO):
    payload = {**payload, "repository": {"full_name": repo}}
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post("/api/github/webhook", content=body, headers={
        "X-GitHub-Event": event, "X-GitHub-Delivery": delivery or str(uuid.uuid4()),
        "X-Hub-Signature-256": sig, "Content-Type": "application/json"})


def out(r):
    assert r.status_code == 200, r.text
    return r.json()["outcome"]


def pr(number=7, branch="claude/axb-0001", sha=SHA1, action="opened", author="claude-bot", merged=False,
       title="Lisandid", base="main", updated=None):
    return {"action": action, "pull_request": {
        "number": number, "title": title, "html_url": f"{URL}/pull/{number}", "user": {"login": author},
        "head": {"ref": branch, "sha": sha}, "base": {"ref": base}, "merged": merged,
        "updated_at": updated or ts()}}


def check(name, conclusion="success", sha=SHA1, number=7, completed=None):
    return {"action": "completed", "check_run": {
        "id": next(_ids), "name": name, "status": "completed", "conclusion": conclusion, "head_sha": sha,
        "completed_at": completed or ts(), "html_url": f"{URL}/runs/1", "pull_requests": [{"number": number}]}}


def review(reviewer="erkki", state="approved", sha=SHA1, number=7, action="submitted", rid=None):
    return {"action": action, "pull_request": {"number": number}, "review": {
        "id": rid or next(_ids), "user": {"login": reviewer}, "state": state, "commit_id": sha, "submitted_at": ts()}}


def all_green(client, sha=SHA1):
    return [out(send(client, "check_run", check(n, sha=sha))) for n in REQUIRED]


def task(api, key="AXB-0001"):
    return api.get(f"/api/tasks/{key}").json()


def opened(hc, sha=SHA1):
    Api(hc, "dev-operator").command("Lisa kassasse lisandid")
    assert out(send(hc, "pull_request", pr(sha=sha))) == "ci_check"


# ------------------------------------------------------------------ the full loop


def test_full_loop_handoff_pr_ci_review_owner_merge(hc, factory, clock):
    op, owner = Api(hc, "dev-operator"), Api(hc, "dev-owner")
    key = op.command("Lisa kassasse lisandid").json()["key"]
    assert worker.run_once(factory, "mock@ci", clock)["status"] == "done"
    assert task(op)["state"] == "HANDOFF" and task(op)["branch"] == "claude/axb-0001"
    assert out(send(hc, "pull_request", pr())) == "ci_check"
    assert all_green(hc) == ["ci_check", "ci_check", "review"]
    t = task(op)
    assert t["state"] == "INDEPENDENT_REVIEW" and t["ci"]["verdict"] == "green"
    assert out(send(hc, "pull_request_review", review())) == "human_approval"
    r = owner.post(f"/api/tasks/{key}/approvals", {"gate": "merge", "decision": "approved"})
    assert r.status_code == 201, r.text
    assert out(send(hc, "pull_request", pr(action="closed", merged=True))) == "done"
    t = task(op)
    assert t["state"] == "DONE"
    assert [e["detail"]["after"] for e in t["events"] if e["action"] == "task.state"] == [
        "CI_CHECK", "INDEPENDENT_REVIEW", "HUMAN_APPROVAL", "DONE"]


# ------------------------------------------------------ required checks per SHA


def test_green_a_then_red_b_does_not_stay_green(hc):
    opened(hc)
    send(hc, "check_run", check("build-test"))
    send(hc, "check_run", check("build-e2e"))
    assert out(send(hc, "check_run", check("secret-scan", "failure"))) == "ready"
    t = task(Api(hc, "dev-viewer"))
    assert t["state"] == "READY" and t["ci"]["verdict"] == "red" and t["ci"]["required_failed"] == ["secret-scan"]


def test_red_b_then_green_a_stays_red_and_counts_one_attempt(hc):
    opened(hc)
    assert out(send(hc, "check_run", check("secret-scan", "failure"))) == "ready"
    assert out(send(hc, "check_run", check("build-e2e", "failure"))) == "ready"     # same SHA: no second attempt
    assert out(send(hc, "check_run", check("build-test"))) == "ready"
    t = task(Api(hc, "dev-viewer"))
    assert t["state"] == "READY" and t["attempts"] == 1


def test_a_missing_or_skipped_required_check_is_not_green(hc):
    opened(hc)
    send(hc, "check_run", check("build-test"))
    send(hc, "check_run", check("build-e2e", "skipped"))
    assert out(send(hc, "check_run", check("some-other-check"))) == "ci_check"
    t = task(Api(hc, "dev-viewer"))
    assert t["state"] == "CI_CHECK" and t["ci"]["missing"] == ["secret-scan"]
    assert t["ci"]["checks"]["build-e2e"] == "skipped"


def test_a_rerun_that_turns_green_replaces_the_earlier_red(hc):
    opened(hc)
    send(hc, "check_run", check("build-test", "failure", completed="2026-12-07T12:00:00Z"))
    send(hc, "check_run", check("build-e2e"))
    send(hc, "check_run", check("secret-scan"))
    assert task(Api(hc, "dev-viewer"))["state"] == "READY"
    assert out(send(hc, "check_run", check("build-test", completed="2026-12-07T12:30:00Z"))) == "review"


def test_out_of_order_old_red_delivered_after_the_rerun_does_not_win(hc):
    opened(hc)
    all_green(hc)
    late = check("build-test", "failure", completed="2026-12-07T11:00:00Z")    # older run, arrives last
    assert out(send(hc, "check_run", late)) == "review"


def test_a_new_head_sha_starts_over_and_stale_checks_do_not_count(hc):
    opened(hc)
    all_green(hc)
    assert out(send(hc, "pull_request_review", review())) == "human_approval"
    assert out(send(hc, "pull_request", pr(sha=SHA2, action="synchronize"))) == "ci_check"
    assert out(send(hc, "check_run", check("build-test", sha=SHA1))) == "stale"
    assert all_green(hc, SHA2)[-1] == "review"           # the old approval was for SHA1


def test_red_ci_limit_fails_the_task(hc):
    opened(hc, sha="1" * 40)
    for i, sha in enumerate(("1" * 40, "2" * 40, "3" * 40)):
        if i:
            send(hc, "pull_request", pr(sha=sha, action="synchronize"))
        send(hc, "check_run", check("build-test", "failure", sha=sha))
    t = task(Api(hc, "dev-viewer"))
    assert t["state"] == "FAILED" and t["attempts"] == 3


def test_no_required_checks_configured_never_promotes(factory, github, clock):
    c = TestClient(create_app(factory, github, clock, env={**ENV, "AXAR_BUILD_REQUIRED_CHECKS": ""}))
    opened(c)
    assert out(send(c, "check_run", check("build-test"))) == "ci_check"
    assert task(Api(c, "dev-viewer"))["ci"]["verdict"] == "not_configured"


# ------------------------------------------------------------------ reviews


def test_stale_approval_after_synchronize_does_not_advance(hc):
    opened(hc)
    send(hc, "pull_request", pr(sha=SHA2, action="synchronize"))
    assert out(send(hc, "pull_request_review", review(sha=SHA1))) == "ci_check"
    all_green(hc, SHA2)
    assert task(Api(hc, "dev-viewer"))["state"] == "INDEPENDENT_REVIEW"


def test_unauthorised_reviewer_and_self_review_do_not_count(hc, factory):
    opened(hc)
    all_green(hc)
    assert out(send(hc, "pull_request_review", review(reviewer="random-person"))) == "review"
    assert out(send(hc, "pull_request_review", review(reviewer="claude-bot"))) == "review"    # PR author
    with factory() as s:
        ev = s.scalars(select(AuditEvent).where(AuditEvent.action == "review.approved")).all()
        assert [e.detail["authorised"] for e in ev] == [False, False]


def test_dismissed_approval_no_longer_counts(hc):
    opened(hc)
    all_green(hc)
    assert out(send(hc, "pull_request_review", review(rid=555))) == "human_approval"
    assert out(send(hc, "pull_request_review", review(rid=555, action="dismissed", state="dismissed"))) == "review"


def test_changes_requested_returns_the_task_until_the_reviewer_approves(hc):
    opened(hc)
    all_green(hc)
    assert out(send(hc, "pull_request_review", review(reviewer="aion-bot", state="changes_requested"))) == "ready"
    assert out(send(hc, "pull_request_review", review(reviewer="erkki"))) == "ready"   # aion still blocks
    assert out(send(hc, "pull_request_review", review(reviewer="aion-bot"))) == "human_approval"


# ------------------------------------------------------------------- merging


def test_merge_without_an_approval_for_this_sha_is_quarantined_and_blocks_dependants(hc):
    op, owner = Api(hc, "dev-operator"), Api(hc, "dev-owner")
    op.command("Lisandid")
    op.command("Soodustused", depends_on=["AXB-0001"])
    send(hc, "pull_request", pr())
    r = owner.post("/api/tasks/AXB-0001/approvals", {"gate": "merge", "decision": "approved"})
    assert r.status_code == 201
    send(hc, "pull_request", pr(sha=SHA2, action="synchronize"))         # approval was for SHA1
    assert out(send(hc, "pull_request", pr(sha=SHA2, action="closed", merged=True))) == "quarantined"
    assert task(op)["state"] == "QUARANTINED"
    assert task(op, "AXB-0002")["blocked_by"] == ["AXB-0001"]
    assert "merge.without_bound_approval" in [e["action"] for e in task(op)["events"]]


def test_merge_approval_needs_a_pr_and_is_per_sha(hc):
    op, owner = Api(hc, "dev-operator"), Api(hc, "dev-owner")
    op.command("Töö")
    r = owner.post("/api/tasks/AXB-0001/approvals", {"gate": "merge", "decision": "approved"})
    assert r.status_code == 409 and r.json()["error"] == "no_pull_request"
    send(hc, "pull_request", pr())
    assert owner.post("/api/tasks/AXB-0001/approvals", {"gate": "merge", "decision": "approved"}).status_code == 201
    assert owner.post("/api/tasks/AXB-0001/approvals", {"gate": "merge", "decision": "approved"}).status_code == 409
    send(hc, "pull_request", pr(sha=SHA2, action="synchronize"))
    assert owner.post("/api/tasks/AXB-0001/approvals", {"gate": "merge", "decision": "approved"}).status_code == 201


def test_closed_without_merge_cancels(hc):
    opened(hc)
    assert out(send(hc, "pull_request", pr(action="closed"))) == "cancelled"


# ------------------------------------------------------- identity and delivery


def test_foreign_repo_other_base_and_unconfigured_repo_are_ignored(hc, factory, github, clock):
    Api(hc, "dev-operator").command("Töö")
    assert out(send(hc, "pull_request", pr(), repo="evil/fork")) == "ignored:foreign_repo"
    assert out(send(hc, "pull_request", pr(base="release"))) == "ignored:other_base"
    assert task(Api(hc, "dev-viewer"))["pr"] is None
    c = TestClient(create_app(factory, github, clock, env={**ENV, "AXAR_BUILD_GITHUB_REPO": ""}))
    assert out(send(c, "pull_request", pr())) == "ignored:repo_not_configured"


def test_out_of_order_pull_request_delivery_is_ignored(hc):
    opened(hc)
    send(hc, "pull_request", pr(sha=SHA2, action="synchronize", updated="2026-12-07T13:00:00Z"))
    assert out(send(hc, "pull_request", pr(sha=SHA1, action="synchronize",
                                           updated="2026-12-07T12:59:00Z"))) == "ignored:older_delivery"
    assert task(Api(hc, "dev-viewer"))["pr"]["head_sha"] == SHA2


def test_duplicate_delivery_bad_signature_and_disabled_webhook(hc, client, factory):
    Api(hc, "dev-operator").command("Töö")
    assert out(send(hc, "pull_request", pr(), delivery="d-1")) == "ci_check"
    assert out(send(hc, "pull_request", pr(action="closed"), delivery="d-1")) == "duplicate"
    r = send(hc, "pull_request", pr(action="closed"), secret="wrong")
    assert r.status_code == 401 and r.json()["error"] == "bad_signature"
    assert task(Api(hc, "dev-viewer"))["state"] == "CI_CHECK"
    r = send(client, "ping", {})                                     # app without a secret
    assert r.status_code == 503 and r.json()["error"] == "webhook_disabled"
    with factory() as s:
        assert s.scalar(select(AuditEvent.id).where(AuditEvent.action == "webhook.bad_signature"))


def test_pr_matching_by_title_and_one_pr_per_task(hc):
    op = Api(hc, "dev-operator")
    op.command("Esimene")
    op.command("Teine")
    assert out(send(hc, "pull_request", pr(number=9, branch="feature/x", title="[AXB-0002] teine"))) == "ci_check"
    assert task(op, "AXB-0002")["state"] == "CI_CHECK" and task(op, "AXB-0001")["state"] == "READY"
    assert out(send(hc, "pull_request", pr(number=10, branch="random"))) == "ignored:no_task"
    assert out(send(hc, "pull_request", pr(number=11, branch="claude/axb-0002-v2"))) == "ignored:second_pr"


def test_check_rows_are_append_only_and_status_shows_the_config(hc, factory, viewer):
    opened(hc)
    send(hc, "check_run", check("build-test"))
    with factory() as s:
        row = s.scalars(select(CheckResult)).one()
        row.conclusion = "success-ish"
        with pytest.raises(AppendOnlyViolation):
            s.flush()
    st = Api(hc, "dev-viewer").get("/api/status").json()["github"]
    assert st["webhook"] is True and st["repo"] == REPO and st["required_checks"] == list(REQUIRED)
    assert viewer.get("/api/status").json()["github"]["webhook"] is False
