"""GitHub webhook -> task state. Closes the loop queue -> draft PR -> CI -> review -> owner -> done.

Only signed deliveries are accepted (HMAC-SHA256, AXAR_BUILD_WEBHOOK_SECRET). Each delivery id is
processed once. A PR belongs to a task when its head branch is `claude/axb-NNNN[-...]` or its title
contains `[AXB-NNNN]`.

    pull_request opened / reopened / synchronize / ready_for_review -> CI_CHECK (new head = new CI)
    check_suite completed (GitHub Actions only, current head only):
        success -> INDEPENDENT_REVIEW
        failure -> READY again for a fix (bounded by max_attempts, then FAILED)
    pull_request_review approved, by someone other than the PR author -> HUMAN_APPROVAL
    pull_request closed: merged -> DONE (only with a recorded owner merge approval, else flagged),
                         not merged -> CANCELLED

Nothing here merges, deploys or pays. GitHub decides; this mirrors it.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import queue
from .models import TERMINAL, Approval, CiRun, Task, TaskLink, WebhookDelivery

KEY_IN_BRANCH = re.compile(r"^claude/(axb-\d{4,})(?:[-/].*)?$", re.I)
KEY_IN_TITLE = re.compile(r"\[(AXB-\d{4,})\]", re.I)
CI_APP = "github-actions"
BAD = ("failure", "timed_out", "cancelled", "action_required", "startup_failure", "stale")


def verify_signature(secret: str, body: bytes, header: str | None) -> bool:
    if not secret or not header or not header.startswith("sha256="):
        return False
    want = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, header[7:])


def _task_for_pr(s: Session, pr: dict) -> Task | None:
    m = KEY_IN_BRANCH.match(pr.get("head", {}).get("ref", "")) or KEY_IN_TITLE.search(pr.get("title", ""))
    if not m:
        return None
    return s.scalar(select(Task).where(Task.key == m.group(1).upper()))


def _link_for_number(s: Session, number: int) -> tuple[Task, TaskLink] | None:
    link = s.scalar(select(TaskLink).where(TaskLink.pr_number == number))
    return None if link is None else (s.get(Task, link.task_id), link)


def _move(s: Session, now: datetime, t: Task, state: str, why: str, **detail) -> None:
    if t.state == state:
        return
    before = t.state
    t.state, t.lease_owner, t.lease_until, t.updated_at = state, None, None, now
    queue.audit(s, now, "github", "task.state", t.key, before=before, after=state, why=why, **detail)


def handle(s: Session, now: datetime, event: str, delivery_id: str, payload: dict) -> str:
    if s.get(WebhookDelivery, delivery_id) is not None:
        return "duplicate"
    outcome = _dispatch(s, now, event, payload)
    s.add(WebhookDelivery(delivery_id=delivery_id, event=event[:40], outcome=outcome[:80], received_at=now))
    return outcome


def _dispatch(s: Session, now: datetime, event: str, p: dict) -> str:
    if event == "ping":
        return "pong"
    if event == "pull_request":
        return _pull_request(s, now, p)
    if event == "check_suite":
        return _check_suite(s, now, p)
    if event == "pull_request_review":
        return _review(s, now, p)
    return "ignored:event"


def _pull_request(s: Session, now: datetime, p: dict) -> str:
    pr, action = p.get("pull_request") or {}, p.get("action")
    t = _task_for_pr(s, pr)
    if t is None:
        return "ignored:no_task"
    link = s.scalar(select(TaskLink).where(TaskLink.task_id == t.id))
    if link is None:
        link = TaskLink(task_id=t.id, pr_number=int(pr["number"]), pr_url=str(pr.get("html_url", ""))[:300],
                        pr_author=str(pr.get("user", {}).get("login", ""))[:80],
                        branch=str(pr.get("head", {}).get("ref", ""))[:200],
                        head_sha=str(pr.get("head", {}).get("sha", ""))[:64], updated_at=now)
        s.add(link)
        queue.audit(s, now, "github", "pr.linked", t.key, pr=link.pr_number, url=link.pr_url)
    elif link.pr_number != int(pr["number"]):
        queue.audit(s, now, "github", "pr.ignored_second", t.key, pr=pr["number"], linked=link.pr_number)
        return "ignored:second_pr"
    link.head_sha, link.updated_at = str(pr.get("head", {}).get("sha", link.head_sha))[:64], now
    if action in ("opened", "reopened", "synchronize", "ready_for_review"):
        if t.state in TERMINAL and action != "reopened":
            return "ignored:final"
        _move(s, now, t, "CI_CHECK", f"pull request {action}", pr=link.pr_number, head=link.head_sha)
        return "ci_check"
    if action == "closed":
        if pr.get("merged"):
            approved = s.scalar(select(Approval.id).where(Approval.task_id == t.id, Approval.gate == "merge",
                                                          Approval.decision == "approved"))
            if not approved:
                queue.audit(s, now, "github", "merge.without_recorded_approval", t.key, pr=link.pr_number)
            _move(s, now, t, "DONE", "pull request merged", approval_recorded=bool(approved))
            return "done"
        _move(s, now, t, "CANCELLED", "pull request closed without merge")
        return "cancelled"
    return "ignored:action"


def _check_suite(s: Session, now: datetime, p: dict) -> str:
    cs = p.get("check_suite") or {}
    if p.get("action") != "completed" or (cs.get("app") or {}).get("slug") != CI_APP:
        return "ignored:not_ci"
    results = []
    for pr in cs.get("pull_requests") or []:
        found = _link_for_number(s, int(pr["number"]))
        if found is None:
            continue
        t, link = found
        if cs.get("head_sha") != link.head_sha:
            queue.audit(s, now, "github", "ci.stale_ignored", t.key, head=cs.get("head_sha"))
            results.append("stale")
            continue
        conclusion = str(cs.get("conclusion") or "unknown")
        s.add(CiRun(task_id=t.id, head_sha=link.head_sha, conclusion=conclusion[:30],
                    url=f"{link.pr_url}/checks"[:300], at=now))
        if t.state != "CI_CHECK":
            results.append("recorded")
            continue
        if conclusion == "success":
            _move(s, now, t, "INDEPENDENT_REVIEW", "CI green", head=link.head_sha)
            results.append("review")
        elif conclusion in BAD:
            t.attempts += 1
            state = "FAILED" if t.attempts >= t.max_attempts else "READY"
            _move(s, now, t, state, f"CI {conclusion}", head=link.head_sha, attempts=t.attempts)
            results.append(state.lower())
        else:
            results.append("recorded")
    return ",".join(results) or "ignored:no_task"


def _review(s: Session, now: datetime, p: dict) -> str:
    if p.get("action") != "submitted":
        return "ignored:action"
    found = _link_for_number(s, int((p.get("pull_request") or {}).get("number", 0)))
    if found is None:
        return "ignored:no_task"
    t, link = found
    review = p.get("review") or {}
    reviewer = str((review.get("user") or {}).get("login", ""))
    state = str(review.get("state", "")).lower()
    if reviewer == link.pr_author:
        queue.audit(s, now, "github", "review.self_ignored", t.key, reviewer=reviewer)
        return "ignored:self_review"
    queue.audit(s, now, "github", f"review.{state}", t.key, reviewer=reviewer)
    if state == "approved" and t.state == "INDEPENDENT_REVIEW":
        _move(s, now, t, "HUMAN_APPROVAL", "independent review approved", reviewer=reviewer)
        return "human_approval"
    if state == "changes_requested" and t.state in ("INDEPENDENT_REVIEW", "HUMAN_APPROVAL"):
        _move(s, now, t, "READY", "changes requested", reviewer=reviewer)
        return "ready"
    return "recorded"
