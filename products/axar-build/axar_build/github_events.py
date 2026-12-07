"""GitHub webhook -> task state. Closes the loop queue -> PR -> CI -> independent review -> owner -> done.

Rules (AION review 07.12 on #105):
- Only signed deliveries (HMAC-SHA256); each delivery id once; only the configured repository and base branch.
- State is RECOMPUTED from everything stored for the PR's CURRENT head SHA on every delivery, never
  stepped forward by one event. So order does not matter and nothing stale can advance a task:
    any required check failed on this SHA          -> READY (one attempt per red SHA; FAILED at the limit)
    a current changes_requested by a reviewer      -> READY
    required checks not all green yet              -> CI_CHECK   (missing and skipped are NOT green)
    green, no valid approval                       -> INDEPENDENT_REVIEW
    green + valid approval                         -> HUMAN_APPROVAL
  A valid approval: state approved, commit_id == current head SHA, reviewer in the authorised list,
  reviewer != PR author, not dismissed, and the reviewer's latest review on this SHA.
- A new head SHA starts over (old checks and approvals no longer count).
- Merged: DONE only with an owner merge approval bound to this PR and the merged head SHA;
  otherwise QUARANTINED (dependants stay blocked). Closed unmerged: CANCELLED.
Nothing here merges, deploys or pays.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import queue
from .models import (
    TERMINAL,
    AgentMessage,
    Approval,
    CheckResult,
    Heartbeat,
    MergeBinding,
    PrReview,
    Task,
    TaskLink,
    WebhookDelivery,
)
from .redact import redact

KEY_IN_BRANCH = re.compile(r"^claude/(axb-\d{4,})(?:[-/].*)?$", re.I)
KEY_IN_TITLE = re.compile(r"\[(AXB-\d{4,})\]", re.I)
GREEN = ("success",)
NEUTRAL_NOT_GREEN = ("skipped", "neutral")     # explicit policy: a skipped required check is not green


CODEX_BOT = "chatgpt-codex-connector[bot]"
# Which account may speak for which agent (AION review of #108): a marker is believed only from that agent's
# own bot. Gemini answers are posted by the relay workflow, Claude by the Claude GitHub App, AION by Codex.
DEFAULT_AGENT_IDENTITIES = (("gemini", "github-actions[bot]"), ("claude", "claude[bot]"), ("aion", CODEX_BOT))
DEFAULT_AGENT_BOTS = tuple(dict.fromkeys(b for _, b in DEFAULT_AGENT_IDENTITIES))
AGENT_MARK = re.compile(r"<!-- axar-agent:(gemini|claude|aion) hop=(\d{1,2}) -->")
ANY_MARK = re.compile(r"axar-agent:", re.I)
MAX_HOP = 50
HANDOFF = re.compile(r"^\s*HANDOFF:\s*(gemini|claude|aion|owner)\b[ \t]*(.*)$", re.I | re.M)


def _identities(items) -> tuple[tuple[str, str], ...]:
    """AXAR_BUILD_AGENT_BOTS="gemini:github-actions[bot],claude:claude[bot],aion:chatgpt-codex-connector[bot]"."""
    out = []
    for item in items:
        agent, _, login = item.partition(":")
        if agent.strip().lower() in ("gemini", "claude", "aion") and login.strip():
            out.append((agent.strip().lower(), login.strip().lower()))
    return tuple(out)


@dataclass(frozen=True)
class GithubConfig:
    repo: str = ""                              # owner/name; empty = linking refused
    base: str = "main"
    required_checks: tuple[str, ...] = ()       # empty = never promoted past CI_CHECK
    reviewers: tuple[str, ...] = ()             # empty = no review counts
    agent_identities: tuple[tuple[str, str], ...] = DEFAULT_AGENT_IDENTITIES   # (agent, bot login)
    secret: str = field(default="", repr=False)

    @classmethod
    def from_env(cls, env=os.environ) -> "GithubConfig":
        split = lambda v: tuple(x.strip() for x in (v or "").split(",") if x.strip())   # noqa: E731
        return cls(repo=env.get("AXAR_BUILD_GITHUB_REPO", ""), base=env.get("AXAR_BUILD_BASE_BRANCH", "main"),
                   required_checks=split(env.get("AXAR_BUILD_REQUIRED_CHECKS")),
                   reviewers=tuple(r.lower() for r in split(env.get("AXAR_BUILD_REVIEWERS"))),
                   agent_identities=_identities(split(env.get("AXAR_BUILD_AGENT_BOTS"))) or DEFAULT_AGENT_IDENTITIES,
                   secret=env.get("AXAR_BUILD_WEBHOOK_SECRET", ""))

    @property
    def agent_bots(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(b for _, b in self.agent_identities))

    def may_speak_for(self, login: str, agent: str) -> bool:
        return (agent, login) in self.agent_identities

    def public(self) -> dict:
        return {"repo": self.repo or None, "base": self.base, "required_checks": list(self.required_checks),
                "reviewers": list(self.reviewers), "webhook": bool(self.secret),
                "agent_bots": list(self.agent_bots),
                "agent_identities": [f"{a}:{b}" for a, b in self.agent_identities]}


def verify_signature(secret: str, body: bytes, header: str | None) -> bool:
    if not secret or not header or not header.startswith("sha256="):
        return False
    want = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, header[7:])


# --------------------------------------------------------------- dispatch


def handle(s: Session, now: datetime, cfg: GithubConfig, event: str, delivery_id: str, payload: dict) -> str:
    if s.get(WebhookDelivery, delivery_id) is not None:
        return "duplicate"
    outcome = _dispatch(s, now, cfg, event, payload)
    s.add(WebhookDelivery(delivery_id=delivery_id, event=event[:40], outcome=outcome[:80], received_at=now))
    return outcome


def _dispatch(s, now, cfg, event, p) -> str:
    if event == "ping":
        return "pong"
    repo = str((p.get("repository") or {}).get("full_name", ""))
    if not cfg.repo:
        queue.audit(s, now, "github", "webhook.repo_not_configured", event=event)
        return "ignored:repo_not_configured"
    if repo.lower() != cfg.repo.lower():
        queue.audit(s, now, "github", "webhook.foreign_repo", repo=repo[:200], event=event)
        return "ignored:foreign_repo"
    if event == "pull_request":
        return _pull_request(s, now, cfg, p)
    if event == "check_run":
        return _check_run(s, now, cfg, p)
    if event == "pull_request_review":
        return _review(s, now, cfg, p)
    if event == "issue_comment":
        return _agent_comment(s, now, cfg, p)
    return "ignored:event"


def _link(s: Session, cfg: GithubConfig, number: int) -> tuple[Task, TaskLink] | None:
    link = s.scalar(select(TaskLink).where(TaskLink.repo == cfg.repo, TaskLink.pr_number == number))
    return None if link is None else (s.get(Task, link.task_id), link)


def _move(s: Session, now: datetime, t: Task, state: str, why: str, **detail) -> None:
    if t.state == state:
        return
    before = t.state
    t.state, t.lease_owner, t.lease_until, t.updated_at = state, None, None, now
    queue.audit(s, now, "github", "task.state", t.key, before=before, after=state, why=why, **detail)


# ---------------------------------------------------------- agent answers


def _agent_comment(s, now, cfg, p) -> str:
    """An agent's answer on the task's issue or PR is recorded on the task (excerpt, handoff) and counts as
    that agent's heartbeat. Only allow-listed bot accounts; Gemini/Claude answers need the relay marker.
    An agent answer never changes the task state: CI, reviews and the owner do."""
    if p.get("action") != "created":
        return "ignored:action"
    c, issue = p.get("comment") or {}, p.get("issue") or {}
    login = str((c.get("user") or {}).get("login", "")).lower()
    body = str(c.get("body") or "")
    if login not in cfg.agent_bots:
        return "ignored:not_agent"
    mark = AGENT_MARK.search(body)
    if mark:
        agent, hop = mark.group(1), int(mark.group(2))
        if hop > MAX_HOP:
            return "ignored:bad_hop"
    elif ANY_MARK.search(body):                     # a marker that does not parse (oversized hop, unknown agent)
        queue.audit(s, now, login, "agent.marker_refused", None, reason="malformed")
        return "ignored:malformed_marker"
    elif cfg.may_speak_for(login, "aion"):
        agent, hop = "aion", 0
    else:
        return "ignored:not_agent"
    if not cfg.may_speak_for(login, agent):         # e.g. Codex wearing a Gemini marker
        queue.audit(s, now, login, "agent.marker_refused", None, reason="identity_mismatch", claimed=agent)
        return "ignored:identity_mismatch"
    number = int(issue.get("number") or 0)
    found = _link(s, cfg, number)
    t = found[0] if found else s.scalar(select(Task).where(Task.github_issue == number, Task.github_mode == "live"))
    if t is None:
        return "ignored:unlinked"
    cid = int(c.get("id") or 0)
    if s.scalar(select(AgentMessage).where(AgentMessage.comment_id == cid)) is not None:
        return "duplicate"
    h = HANDOFF.search(body)
    text = HANDOFF.sub("", AGENT_MARK.sub("", body)).strip()
    s.add(AgentMessage(task_id=t.id, comment_id=cid, agent=agent, author=login[:80], hop=hop,
                       url=str(c.get("html_url", ""))[:300], handoff_to=h.group(1).lower() if h else None,
                       handoff_note=redact(h.group(2).strip())[0][:500] if h else "",
                       excerpt=redact(text)[0][:2000], at=now))
    wid = f"agent:{agent}"
    hb = s.get(Heartbeat, wid)
    if hb is None:
        s.add(Heartbeat(worker_id=wid, kind="github-agent", task_key=t.key, seen_at=now))
    else:
        hb.kind, hb.task_key, hb.seen_at = "github-agent", t.key, now
    queue.audit(s, now, login, "agent.answered", t.key, agent=agent, hop=hop,
                handoff=h.group(1).lower() if h else None)
    if h and h.group(1).lower() == "owner":
        queue.audit(s, now, login, "agent.needs_owner", t.key, note=redact(h.group(2).strip())[0][:300])
    return f"agent:{agent}"


# ----------------------------------------------------------- pull_request


def _pull_request(s, now, cfg, p) -> str:
    pr, action = p.get("pull_request") or {}, p.get("action")
    base = str((pr.get("base") or {}).get("ref", ""))
    if base != cfg.base:
        return "ignored:other_base"
    m = KEY_IN_BRANCH.match((pr.get("head") or {}).get("ref", "")) or KEY_IN_TITLE.search(pr.get("title", ""))
    t = s.scalar(select(Task).where(Task.key == m.group(1).upper())) if m else None
    if t is None:
        return "ignored:no_task"
    number, head = int(pr["number"]), str((pr.get("head") or {}).get("sha", ""))[:64]
    updated = str(pr.get("updated_at") or "")
    link = s.scalar(select(TaskLink).where(TaskLink.task_id == t.id))
    if link is None:
        link = TaskLink(task_id=t.id, repo=cfg.repo, pr_number=number, pr_url=str(pr.get("html_url", ""))[:300],
                        pr_author=str((pr.get("user") or {}).get("login", "")).lower()[:80],
                        branch=str((pr.get("head") or {}).get("ref", ""))[:200], base_ref=base, head_sha=head,
                        pr_updated_at=updated, updated_at=now)
        s.add(link)
        s.flush()
        queue.audit(s, now, "github", "pr.linked", t.key, pr=number, url=link.pr_url, head=head)
    elif link.pr_number != number:
        queue.audit(s, now, "github", "pr.ignored_second", t.key, pr=number, linked=link.pr_number)
        return "ignored:second_pr"
    elif updated and link.pr_updated_at and updated < link.pr_updated_at:
        queue.audit(s, now, "github", "pr.out_of_order_ignored", t.key, pr=number, head=head)
        return "ignored:older_delivery"
    else:
        if head and head != link.head_sha:
            queue.audit(s, now, "github", "pr.new_head", t.key, before=link.head_sha, after=head)
            link.head_sha = head            # old checks and approvals stop counting
        link.pr_updated_at = updated or link.pr_updated_at
        link.updated_at = now

    if action == "closed":
        if not pr.get("merged"):
            _move(s, now, t, "CANCELLED", "pull request closed without merge")
            return "cancelled"
        bound = s.scalar(select(MergeBinding).join(Approval, Approval.id == MergeBinding.approval_id).where(
            Approval.task_id == t.id, Approval.gate == "merge", Approval.decision == "approved",
            MergeBinding.pr_number == number, MergeBinding.head_sha == head))
        if bound is None:
            queue.audit(s, now, "github", "merge.without_bound_approval", t.key, pr=number, head=head)
            _move(s, now, t, "QUARANTINED", "merged without an owner approval for this PR and SHA")
            return "quarantined"
        _move(s, now, t, "DONE", "pull request merged with owner approval", head=head)
        return "done"
    if t.state in TERMINAL and action != "reopened":
        return "ignored:final"
    if t.state == "QUARANTINED":
        return "ignored:quarantined"
    return evaluate(s, now, cfg, t, link)


# -------------------------------------------------------------- check_run


def _check_run(s, now, cfg, p) -> str:
    cr = p.get("check_run") or {}
    if p.get("action") != "completed" or cr.get("status") != "completed":
        return "ignored:not_completed"
    results = []
    for ref in cr.get("pull_requests") or []:
        found = _link(s, cfg, int(ref["number"]))
        if found is None:
            continue
        t, link = found
        if s.scalar(select(CheckResult.id).where(CheckResult.check_run_id == int(cr["id"]))) is None:
            s.add(CheckResult(check_run_id=int(cr["id"]), task_id=t.id, head_sha=str(cr.get("head_sha", ""))[:64],
                              name=str(cr.get("name", ""))[:200], conclusion=str(cr.get("conclusion") or "unknown")[:30],
                              completed_at=str(cr.get("completed_at") or ""),
                              url=str(cr.get("html_url", ""))[:300], received_at=now))
            s.flush()
        if cr.get("head_sha") != link.head_sha:
            results.append("stale")
            continue
        if t.state in TERMINAL or t.state == "QUARANTINED":
            results.append("recorded")
            continue
        results.append(evaluate(s, now, cfg, t, link))
    return ",".join(results) or "ignored:no_task"


# ----------------------------------------------------------------- review


def _review(s, now, cfg, p) -> str:
    action = p.get("action")
    found = _link(s, cfg, int((p.get("pull_request") or {}).get("number", 0)))
    if found is None:
        return "ignored:no_task"
    t, link = found
    rv = p.get("review") or {}
    rid = int(rv.get("id", 0))
    row = s.scalar(select(PrReview).where(PrReview.review_id == rid))
    if action == "dismissed":
        if row is None:
            row = PrReview(review_id=rid, task_id=t.id, reviewer=str((rv.get("user") or {}).get("login", "")).lower(),
                           state=str(rv.get("state", "")).lower(), commit_id=str(rv.get("commit_id", "")),
                           submitted_at=str(rv.get("submitted_at") or ""), dismissed=True)
            s.add(row)
        row.dismissed = True
        queue.audit(s, now, "github", "review.dismissed", t.key, reviewer=row.reviewer)
    elif action == "submitted":
        if row is None:
            row = PrReview(review_id=rid, task_id=t.id, reviewer=str((rv.get("user") or {}).get("login", "")).lower(),
                           state=str(rv.get("state", "")).lower(), commit_id=str(rv.get("commit_id", ""))[:64],
                           submitted_at=str(rv.get("submitted_at") or ""), dismissed=False)
            s.add(row)
            queue.audit(s, now, "github", f"review.{row.state}", t.key, reviewer=row.reviewer, commit=row.commit_id,
                        authorised=row.reviewer in cfg.reviewers and row.reviewer != link.pr_author)
    else:
        return "ignored:action"
    s.flush()
    if t.state in TERMINAL or t.state == "QUARANTINED":
        return "recorded"
    return evaluate(s, now, cfg, t, link)


# -------------------------------------------------------------- the rule


def ci_status(s: Session, cfg: GithubConfig, t: Task, link: TaskLink) -> dict:
    """Latest result per check name on the current head SHA, judged against the required list."""
    latest: dict[str, CheckResult] = {}
    for r in s.scalars(select(CheckResult).where(CheckResult.task_id == t.id, CheckResult.head_sha == link.head_sha)
                       .order_by(CheckResult.completed_at, CheckResult.id)):
        latest[r.name] = r                    # later completion of the same check replaces the earlier one
    failed = sorted(n for n, r in latest.items() if r.conclusion not in GREEN + NEUTRAL_NOT_GREEN)
    required_failed = [n for n in failed if n in cfg.required_checks]
    missing = [n for n in cfg.required_checks if n not in latest]
    not_green = [n for n in cfg.required_checks if n in latest and latest[n].conclusion not in GREEN]
    if not cfg.required_checks:
        verdict = "not_configured"
    elif required_failed:
        verdict = "red"
    elif missing or not_green:
        verdict = "pending"
    else:
        verdict = "green"
    return {"verdict": verdict, "head_sha": link.head_sha, "missing": missing, "failed": failed,
            "required_failed": required_failed,
            "checks": {n: r.conclusion for n, r in sorted(latest.items())}}


def review_status(s: Session, cfg: GithubConfig, t: Task, link: TaskLink) -> dict:
    latest: dict[str, PrReview] = {}
    for r in s.scalars(select(PrReview).where(PrReview.task_id == t.id, PrReview.commit_id == link.head_sha)
                       .order_by(PrReview.submitted_at, PrReview.id)):
        if r.state in ("approved", "changes_requested"):
            latest[r.reviewer] = r
    valid = sorted(n for n, r in latest.items() if r.state == "approved" and not r.dismissed
                   and n in cfg.reviewers and n != link.pr_author)
    blocking = sorted(n for n, r in latest.items() if r.state == "changes_requested" and not r.dismissed
                      and n in cfg.reviewers)
    return {"approved_by": valid, "changes_requested_by": blocking}


def evaluate(s: Session, now: datetime, cfg: GithubConfig, t: Task, link: TaskLink) -> str:
    ci, rv = ci_status(s, cfg, t, link), review_status(s, cfg, t, link)
    if ci["verdict"] == "red":
        if link.failed_sha != link.head_sha:          # one attempt per red head, however many checks fail
            link.failed_sha = link.head_sha
            t.attempts += 1
        state = "FAILED" if t.attempts >= t.max_attempts else "READY"
        _move(s, now, t, state, "required check failed", head=link.head_sha, failed=ci["required_failed"],
              attempts=t.attempts)
        return state.lower()
    if rv["changes_requested_by"]:
        _move(s, now, t, "READY", "changes requested", reviewers=rv["changes_requested_by"], head=link.head_sha)
        return "ready"
    if ci["verdict"] != "green":
        _move(s, now, t, "CI_CHECK", f"required checks {ci['verdict']}", head=link.head_sha, missing=ci["missing"])
        return "ci_check"
    if not rv["approved_by"]:
        _move(s, now, t, "INDEPENDENT_REVIEW", "required checks green", head=link.head_sha)
        return "review"
    _move(s, now, t, "HUMAN_APPROVAL", "green and independently approved", head=link.head_sha,
          reviewers=rv["approved_by"])
    return "human_approval"
