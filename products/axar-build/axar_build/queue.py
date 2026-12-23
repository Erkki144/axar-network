"""Durable task queue: commands -> tasks with durable ids, dependencies, leases,
heartbeats, bounded retries, a kill switch and approvals. Every change is audited.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import (
    TERMINAL,
    AgentDispatch,
    Approval,
    Attachment,
    AuditEvent,
    CheckResult,
    Command,
    Control,
    Heartbeat,
    MergeBinding,
    PrReview,
    Task,
    TaskDependency,
    TaskLink,
)
from .redact import redact

MAX_ATTACHMENT = 1_000_000
MAX_ATTACHMENTS = 5
LEASE = timedelta(minutes=10)
HEARTBEAT_ALIVE = timedelta(seconds=90)
GATES = ("merge", "deploy", "paid_model")


class BuildError(Exception):
    status = 400
    code = "invalid"

    def __init__(self, msg: str, code: str | None = None, status: int | None = None):
        super().__init__(msg)
        self.code = code or self.code
        self.status = status or self.status


class Conflict(BuildError):
    status, code = 409, "conflict"


class NotFound(BuildError):
    status, code = 404, "not_found"


class Stopped(BuildError):
    status, code = 423, "stopped"


def _aware(dt: datetime | None) -> datetime | None:
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def audit(s: Session, now: datetime, actor: str, action: str, key: str | None = None, **detail) -> None:
    s.add(AuditEvent(at=now, actor=actor, action=action, task_key=key, detail=detail))


def control(s: Session) -> Control:
    c = s.get(Control, 1)
    if c is None:
        c = Control(id=1, stopped=False, stop_reason="", budget_cents=0, spent_cents=0)
        s.add(c)
        s.flush()
    return c


def task_by_key(s: Session, key: str) -> Task:
    t = s.scalar(select(Task).where(Task.key == key))
    if t is None:
        raise NotFound(f"task {key} not found")
    return t


# ---------------------------------------------------------------- commands


@dataclass
class AttachmentIn:
    name: str
    content_type: str
    data: bytes


def _hash(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def submit_command(s: Session, mapper, *, now: datetime, author: str, project: str, text: str,
                   idempotency_key: str, attachments: list[AttachmentIn] = (), depends_on: list[str] = (),
                   source: str = "text") -> tuple[Task, bool]:
    """Store a command and create its task. Same key + same body returns the same task."""
    if not text.strip():
        raise BuildError("command text is empty", "empty")
    if len(attachments) > MAX_ATTACHMENTS:
        raise BuildError(f"at most {MAX_ATTACHMENTS} attachments", "too_many_attachments")
    for a in attachments:
        if len(a.data) > MAX_ATTACHMENT:
            raise BuildError(f"{a.name}: attachment over {MAX_ATTACHMENT} bytes", "attachment_too_large")
    req = _hash(author, project, text, source, sorted(depends_on),
                [(a.name, hashlib.sha256(a.data).hexdigest()) for a in attachments])
    prior = s.scalar(select(Command).where(Command.idempotency_key == idempotency_key))
    if prior is not None:
        if prior.request_hash != req:
            raise Conflict("idempotency key reused with a different command", "idempotency_conflict")
        return s.scalar(select(Task).where(Task.command_id == prior.id)), False

    clean, n = redact(text)
    cmd = Command(idempotency_key=idempotency_key, request_hash=req, author=author, project=project,
                  text=clean, redactions=n, source=source, created_at=now)
    s.add(cmd)
    s.flush()
    for a in attachments:
        s.add(Attachment(command_id=cmd.id, name=a.name[:200], content_type=a.content_type[:100],
                         size=len(a.data), sha256=hashlib.sha256(a.data).hexdigest(), data=a.data))
    seq = (s.scalar(select(func.max(Task.id))) or 0) + 1
    title = clean.strip().splitlines()[0][:120]
    t = Task(key=f"AXB-{seq:04d}", command_id=cmd.id, project=project, title=title, state="READY",
             created_at=now, updated_at=now)
    s.add(t)
    s.flush()
    for k in depends_on:
        add_dependency(s, now, author, t.key, k, _audit=False)
    audit(s, now, author, "command.received", t.key, redactions=n, attachments=len(attachments),
          depends_on=list(depends_on), source=source)
    if n:
        audit(s, now, "system", "secret.redacted", t.key, count=n)
    _map_issue(s, mapper, now, t, clean)
    return t, True


def _map_issue(s: Session, mapper, now: datetime, t: Task, text: str) -> None:
    body = (f"AXAR BUILD task **{t.key}** (project `{t.project}`)\n\n{text}\n\n"
            "_Created by the AXAR BUILD command inbox. No merge, deploy or real payment without the "
            "owner's separate approval._")
    try:
        number = mapper.create_issue(f"[{t.key}] {t.title}", body, ["axar-build"])
    except Exception as e:                      # noqa: BLE001 - recorded, task stays usable
        audit(s, now, "system", "github.failed", t.key, mode=mapper.mode, error=redact(str(e))[0][:300])
        return
    t.github_issue, t.github_mode = number, mapper.mode
    audit(s, now, "system", "github.mapped", t.key, mode=mapper.mode, issue=number)


def add_dependency(s: Session, now: datetime, actor: str, key: str, depends_on: str, _audit=True) -> None:
    t, d = task_by_key(s, key), task_by_key(s, depends_on)
    if t.id == d.id:
        raise BuildError("a task cannot depend on itself", "dependency_cycle")
    # cycle check: d must not (transitively) depend on t
    seen, stack = set(), [d.id]
    while stack:
        cur = stack.pop()
        if cur == t.id:
            raise BuildError(f"{depends_on} already depends on {key}", "dependency_cycle")
        if cur in seen:
            continue
        seen.add(cur)
        stack += list(s.scalars(select(TaskDependency.depends_on_id).where(TaskDependency.task_id == cur)))
    if s.scalar(select(TaskDependency.id).where(TaskDependency.task_id == t.id,
                                                TaskDependency.depends_on_id == d.id)) is None:
        s.add(TaskDependency(task_id=t.id, depends_on_id=d.id))
        if _audit:
            audit(s, now, actor, "task.dependency_added", key, depends_on=depends_on)


def blocked_by(s: Session, t: Task) -> list[str]:
    rows = s.execute(select(Task.key, Task.state).join(TaskDependency, TaskDependency.depends_on_id == Task.id)
                     .where(TaskDependency.task_id == t.id)).all()
    return [k for k, st in rows if st != "DONE"]


# ------------------------------------------------------------------- leases


def _expire(s: Session, now: datetime) -> None:
    for t in s.scalars(select(Task).where(Task.state == "IMPLEMENTING")):
        if t.lease_until and _aware(t.lease_until) < now:
            owner = t.lease_owner
            t.lease_owner, t.lease_until, t.updated_at = None, None, now
            t.state = "FAILED" if t.attempts >= t.max_attempts else "READY"
            audit(s, now, "system", "lease.expired", t.key, worker=owner, attempts=t.attempts, state=t.state)


def lease_next(s: Session, now: datetime, worker_id: str, ttl: timedelta = LEASE, *,
               only_key: str | None = None, branch_prefix: str = "claude") -> Task | None:
    # Opt-in local worker claims only the selected task; never hijack an existing Claude branch.
    if branch_prefix not in ("claude", "aion") or (branch_prefix != "claude" and only_key is None):
        raise BuildError("local worker requires an explicit task and known branch prefix")
    c = control(s)
    if c.stopped:
        raise Stopped(f"kill switch is on: {c.stop_reason}")
    _expire(s, now)
    # PostgreSQL: rows another worker is leasing right now are skipped, not waited for;
    # the version column still refuses a double lease if two sessions race anyway.
    candidates = select(Task.id).where(Task.state == "READY")
    if only_key is not None:
        candidates = candidates.where(Task.key == only_key)
    elif branch_prefix == "claude":
        # A failed local proposal stays assigned to the explicit local runner.
        candidates = candidates.where((Task.branch.is_(None)) | (~Task.branch.like("aion/axb-%")))
    for tid in s.scalars(candidates.order_by(Task.id)).all():
        t = s.get(Task, tid)
        if blocked_by(s, t):
            continue
        t = s.scalar(select(Task).where(Task.id == tid, Task.state == "READY")
                     .with_for_update(skip_locked=True).execution_options(populate_existing=True))
        if t is None:
            continue
        branch = f"{branch_prefix}/{t.key.lower()}"
        if only_key is not None and t.branch not in (None, branch):
            continue                                # another runner owns this branch
        if only_key is None and t.branch and t.branch.startswith("aion/axb-"):
            continue                                # re-check after locking
        t.state, t.lease_owner, t.lease_until = "IMPLEMENTING", worker_id, now + ttl
        t.branch = t.branch or branch                # reserved branch name, not a push
        t.attempts += 1
        t.updated_at = now
        audit(s, now, worker_id, "task.leased", t.key, attempt=t.attempts)
        s.flush()                       # version check: a second worker leasing the same row fails here
        return t
    return None


def _held(s: Session, now: datetime, worker_id: str, key: str) -> Task:
    t = task_by_key(s, key)
    if t.state != "IMPLEMENTING" or t.lease_owner != worker_id or _aware(t.lease_until) < now:
        raise Conflict(f"{worker_id} does not hold a live lease on {key}", "lease_lost")
    return t


def heartbeat(s: Session, now: datetime, worker_id: str, kind: str, key: str | None = None) -> None:
    hb = s.get(Heartbeat, worker_id)
    if hb is None:
        s.add(Heartbeat(worker_id=worker_id, kind=kind, task_key=key, seen_at=now))
    else:
        hb.kind, hb.task_key, hb.seen_at = kind, key, now
    if key:
        _held(s, now, worker_id, key).lease_until = now + LEASE


def complete(s: Session, now: datetime, worker_id: str, key: str, result: dict, state: str = "DONE") -> Task:
    if state not in ("DONE", "HANDOFF"):
        raise BuildError("a worker finishes a task as DONE or HANDOFF")
    t = _held(s, now, worker_id, key)
    t.state, t.result = state, json.loads(redact(json.dumps(result))[0])
    t.lease_owner, t.lease_until, t.updated_at = None, None, now
    audit(s, now, worker_id, "task.completed" if state == "DONE" else "task.handoff", key,
          simulated=bool(result.get("simulated")), branch=t.branch)
    return t


def fail(s: Session, now: datetime, worker_id: str, key: str, error: str) -> Task:
    t = _held(s, now, worker_id, key)
    t.lease_owner, t.lease_until, t.updated_at = None, None, now
    t.state = "FAILED" if t.attempts >= t.max_attempts else "READY"
    audit(s, now, worker_id, "task.failed_attempt", key, attempt=t.attempts, state=t.state,
          error=redact(error)[0][:500])
    return t


def cancel(s: Session, now: datetime, actor: str, key: str, reason: str) -> Task:
    t = task_by_key(s, key)
    if t.state in TERMINAL:
        raise Conflict(f"{key} is already {t.state}", "already_final")
    t.state, t.lease_owner, t.lease_until, t.updated_at = "CANCELLED", None, None, now
    audit(s, now, actor, "task.cancelled", key, reason=redact(reason)[0])
    return t


# ----------------------------------------------------------------- control


def set_stop(s: Session, now: datetime, actor: str, stopped: bool, reason: str) -> Control:
    c = control(s)
    if stopped and not reason.strip():
        raise BuildError("say why the kill switch is turned on", "reason_required")
    c.stopped, c.stop_reason, c.updated_at = stopped, redact(reason)[0] if stopped else "", now
    audit(s, now, actor, "control.stop" if stopped else "control.resume", reason=c.stop_reason)
    return c


def set_budget(s: Session, now: datetime, actor: str, cents: int) -> Control:
    if cents < 0:
        raise BuildError("budget cannot be negative")
    c = control(s)
    before = c.budget_cents
    c.budget_cents, c.updated_at = cents, now
    audit(s, now, actor, "control.budget", before_cents=before, after_cents=cents)
    return c


def record_approval(s: Session, now: datetime, actor: str, key: str, gate: str, decision: str,
                    note: str) -> Approval:
    """Records a decision. A merge approval is bound to the task's current PR and head SHA: a new push
    needs a new approval. Recording never merges, deploys or pays."""
    if gate not in GATES or decision not in ("approved", "rejected"):
        raise BuildError("gate must be merge, deploy or paid_model; decision approved or rejected")
    t = task_by_key(s, key)
    link = s.scalar(select(TaskLink).where(TaskLink.task_id == t.id))
    if gate == "merge" and link is None:
        raise Conflict(f"{key} has no pull request yet; a merge approval needs a PR and its head SHA",
                       "no_pull_request")
    prior = s.scalars(select(Approval).where(Approval.task_id == t.id, Approval.gate == gate)).all()
    for a in prior:
        b = s.scalar(select(MergeBinding).where(MergeBinding.approval_id == a.id))
        if gate != "merge" or (b and b.pr_number == link.pr_number and b.head_sha == link.head_sha):
            raise Conflict(f"{gate} on {key} is already decided", "already_decided")
    a = Approval(task_id=t.id, gate=gate, decision=decision, by=actor, note=redact(note)[0], created_at=now)
    s.add(a)
    s.flush()
    detail = {}
    if gate == "merge":
        s.add(MergeBinding(approval_id=a.id, pr_number=link.pr_number, head_sha=link.head_sha))
        detail = {"pr": link.pr_number, "head": link.head_sha}
    audit(s, now, actor, f"approval.{decision}", key, gate=gate, **detail,
          effect="recorded only; nothing is merged, deployed or paid by this record")
    return a


# ------------------------------------------------------------------ agents

AGENTS = ("gemini", "claude")
AGENT_TASKS = ("review", "audit", "ask")


DISPATCH_STALE = timedelta(minutes=2)       # a pending intent older than this may have crashed mid-send
DISPATCH_COOLDOWN = timedelta(minutes=10)   # one dispatch per (task, agent) in this window


def _dispatch_out(d: AgentDispatch, mode: str, replay: bool = False) -> dict:
    return {"id": d.id, "agent": d.agent, "task": d.task, "on": d.number, "mode": mode, "status": d.status,
            "comment_id": d.comment_id, "replay": replay}


def dispatch_agent(factory, mapper, now: datetime, actor: str, key: str, agent: str, task: str, note: str,
                   request_key: str, live_enabled: bool) -> dict:
    """Asks an agent to work on the task by posting `/gemini …` or `/claude …` on the task's PR (if linked) or
    issue; the GitHub relay (docs/agents/COLLABORATION.md) does the rest.

    Two phases (AION review of #108): a durable intent is committed first (unique request key, one open
    slot per task+agent), then the comment is posted with a stable marker. A send whose outcome is unknown
    (timeout, crash before the local commit) is reconciled by looking for that marker before anything is
    posted again. The kill switch and the task state are re-checked right before sending."""
    if agent not in AGENTS or task not in AGENT_TASKS:
        raise BuildError("agent must be gemini or claude; task review, audit or ask")
    if not 8 <= len(request_key or "") <= 80:
        raise BuildError("Idempotency-Key must be 8-80 characters")
    if mapper.mode == "live" and not live_enabled:
        raise Conflict("live agent dispatch is off until the owner enables it (AXAR_BUILD_AGENT_DISPATCH=1)",
                       "dispatch_disabled")
    note = redact(note)[0][:1000].replace("\n", " ")
    rhash = hashlib.sha256(json.dumps([key, agent, task, note]).encode()).hexdigest()
    with factory() as s:
        d = s.scalar(select(AgentDispatch).where(AgentDispatch.request_key == request_key))
        if d is not None:
            if d.request_hash != rhash:
                raise Conflict("this Idempotency-Key was used for another request", "idempotency_key_reused")
            if d.status == "sent":
                return _dispatch_out(d, mapper.mode, replay=True)
            if d.status == "refused":
                raise Conflict(f"this dispatch was refused: {d.error}", "dispatch_refused")
            if d.status == "pending" and now - _aware(d.created_at) < DISPATCH_STALE:
                raise Conflict("this dispatch is still being sent", "dispatch_in_progress")
            return _send(factory, mapper, now, actor, d.id, reconcile=True)
        if control(s).stopped:
            raise Stopped("kill switch is on: agents are not started")
        t = task_by_key(s, key)
        if t.state in TERMINAL:
            raise Conflict(f"{key} is {t.state}")
        link = s.scalar(select(TaskLink).where(TaskLink.task_id == t.id))
        number = link.pr_number if link else t.github_issue
        if number is None or (mapper.mode == "live" and (t.github_mode != "live" and link is None)):
            raise Conflict(f"{key} has no GitHub issue or PR to post on", "no_github_thread")
        slot = f"{t.id}:{agent}"
        recent = s.scalar(select(AgentDispatch).where(
            AgentDispatch.task_id == t.id, AgentDispatch.agent == agent, AgentDispatch.status == "sent",
            AgentDispatch.updated_at > now - DISPATCH_COOLDOWN))
        if recent is not None:
            raise Conflict(f"{agent} was already asked about {key}; wait for the answer", "already_dispatched")
        # A sent dispatch keeps the slot through the cooldown, so a request that passed the check above
        # before that send finished still collides on the unique slot (race seen in CI on main). The slot
        # of a dispatch sent before the cooldown is released here, in the same transaction as the insert.
        s.execute(update(AgentDispatch).where(
            AgentDispatch.active == slot, AgentDispatch.status == "sent",
            AgentDispatch.updated_at <= now - DISPATCH_COOLDOWN).values(active=None)
            .execution_options(synchronize_session=False))
        did = str(uuid.uuid4())
        body = (f"/{agent} {task} {note}".rstrip() +
                f"\n\n_AXAR BUILD {key} · saatis {actor} · nõuandev; ükski agent ei ühenda ega avalda._"
                f"\n<!-- axar-dispatch:{did} -->")
        s.add(AgentDispatch(id=did, request_key=request_key, request_hash=rhash, task_id=t.id, agent=agent,
                            task=task, number=number, body=body, active=slot, status="pending",
                            actor=actor, created_at=now, updated_at=now))
        audit(s, now, actor, "agent.dispatch_intent", key, agent=agent, task=task, on=number, dispatch=did)
        try:
            s.commit()
        except IntegrityError:
            s.rollback()
            holder = s.scalar(select(AgentDispatch.status).where(AgentDispatch.active == slot))
            if holder == "sent":
                raise Conflict(f"{agent} was already asked about {key}; wait for the answer",
                               "already_dispatched") from None
            raise Conflict(f"{agent} is already being asked about {key}", "dispatch_in_progress") from None
    return _send(factory, mapper, now, actor, did, reconcile=False)


def _send(factory, mapper, now: datetime, actor: str, did: str, reconcile: bool) -> dict:
    with factory() as s:
        d = s.get(AgentDispatch, did)
        t = s.get(Task, d.task_id)

        def finish(status: str, error: str = "", comment_id: int | None = None, action: str = "") -> None:
            d.status, d.error, d.updated_at = status, error[:300], now
            if comment_id is not None:
                d.comment_id = comment_id
            if status == "refused":                              # sent keeps the slot through the cooldown
                d.active = None
            audit(s, now, actor, action or f"agent.dispatch_{status}", t.key, agent=d.agent, dispatch=d.id,
                  on=d.number, **({"error": error[:300]} if error else {}))
            s.commit()

        if control(s).stopped:                                   # owner stopped everything since the intent
            finish("refused", "kill switch is on")
            raise Stopped("kill switch is on: agents are not started")
        if t.state in TERMINAL:
            finish("refused", f"task is {t.state}")
            raise Conflict(f"{t.key} is {t.state}")
        marker = f"<!-- axar-dispatch:{d.id} -->"
        if reconcile:
            try:
                found = mapper.find_comment(d.number, marker,
                                            (_aware(d.created_at) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ"))
            except Exception as e:                               # noqa: BLE001 - still unknown; never repost
                finish("ambiguous", redact(str(e))[0])
                raise BuildError("GitHub did not answer; retry with the same Idempotency-Key", "github_ambiguous",
                                 502) from None
            if found is not None:
                finish("sent", comment_id=found, action="agent.dispatch_reconciled")
                return _dispatch_out(d, mapper.mode, replay=True)
        try:
            comment_id = mapper.comment(d.number, d.body)
        except Exception as e:                                   # noqa: BLE001 - GitHub may have accepted it
            finish("ambiguous", redact(str(e))[0])
            raise BuildError("GitHub did not confirm the comment; retry with the same Idempotency-Key "
                             "(it checks GitHub first and never posts twice)", "github_ambiguous", 502) from None
        finish("sent", comment_id=comment_id, action="agent.dispatched")
        return _dispatch_out(d, mapper.mode)


# ------------------------------------------------------------------ views


def task_out(s: Session, t: Task, detail: bool = False, cfg=None) -> dict:
    out = {"key": t.key, "title": t.title, "project": t.project, "state": t.state, "attempts": t.attempts,
           "max_attempts": t.max_attempts, "lease_owner": t.lease_owner,
           "lease_until": _aware(t.lease_until).isoformat() if t.lease_until else None,
           "github": {"mode": t.github_mode, "issue": t.github_issue}, "blocked_by": blocked_by(s, t),
           "simulated": bool((t.result or {}).get("simulated")), "updated_at": _aware(t.updated_at).isoformat(),
           "branch": t.branch, "pr": None, "ci": None}
    link = s.scalar(select(TaskLink).where(TaskLink.task_id == t.id))
    if link is not None:
        out["pr"] = {"number": link.pr_number, "url": link.pr_url, "head_sha": link.head_sha, "author": link.pr_author}
        if cfg is not None:
            from . import github_events
            out["ci"] = github_events.ci_status(s, cfg, t, link)
            out["review"] = github_events.review_status(s, cfg, t, link)
    if detail:
        out["ci_runs"] = [{"head_sha": r.head_sha, "name": r.name, "conclusion": r.conclusion, "url": r.url,
                           "completed_at": r.completed_at}
                          for r in s.scalars(select(CheckResult).where(CheckResult.task_id == t.id)
                                             .order_by(CheckResult.completed_at, CheckResult.id))]
        out["reviews"] = [{"reviewer": r.reviewer, "state": r.state, "commit_id": r.commit_id, "dismissed": r.dismissed}
                          for r in s.scalars(select(PrReview).where(PrReview.task_id == t.id).order_by(PrReview.id))]
        cmd = s.get(Command, t.command_id) if t.command_id else None
        out["command"] = None if cmd is None else {
            "text": cmd.text, "author": cmd.author, "source": cmd.source, "redactions": cmd.redactions,
            "attachments": [{"name": a.name, "size": a.size, "content_type": a.content_type, "sha256": a.sha256}
                            for a in s.scalars(select(Attachment).where(Attachment.command_id == cmd.id))]}
        out["result"] = t.result
        out["approvals"] = [{"gate": a.gate, "decision": a.decision, "by": a.by, "note": a.note}
                            for a in s.scalars(select(Approval).where(Approval.task_id == t.id))]
        from .models import AgentMessage
        out["agent_messages"] = [
            {"agent": m.agent, "author": m.author, "hop": m.hop, "url": m.url, "handoff_to": m.handoff_to,
             "handoff_note": m.handoff_note, "excerpt": m.excerpt, "at": _aware(m.at).isoformat()}
            for m in s.scalars(select(AgentMessage).where(AgentMessage.task_id == t.id).order_by(AgentMessage.id))]
        from .gateway import call_out
        from .models import ModelCall
        out["model_calls"] = [call_out(r) for r in s.scalars(select(ModelCall).where(ModelCall.task_key == t.key)
                                                             .order_by(ModelCall.id))]
        out["events"] = [{"at": _aware(e.at).isoformat(), "actor": e.actor, "action": e.action, "detail": e.detail}
                         for e in s.scalars(select(AuditEvent).where(AuditEvent.task_key == t.key)
                                            .order_by(AuditEvent.id))]
    return out


def _github_cfg(env):
    from .github_events import GithubConfig
    return GithubConfig.from_env(env)


def status(s: Session, now: datetime, mapper_mode: str, env=None, transport_ready: bool = False) -> dict:
    import os

    from . import gateway
    c = control(s)
    counts = dict(s.execute(select(Task.state, func.count()).group_by(Task.state)).all())
    workers = [{"worker_id": h.worker_id, "kind": h.kind, "task": h.task_key, "seen_at": _aware(h.seen_at).isoformat(),
                "alive": now - _aware(h.seen_at) <= HEARTBEAT_ALIVE}
               for h in s.scalars(select(Heartbeat).order_by(Heartbeat.seen_at.desc()))]
    return {"counts": counts, "workers": workers,
            "control": {"stopped": c.stopped, "stop_reason": c.stop_reason, "budget_cents": c.budget_cents,
                        "spent_cents": c.spent_cents},
            "github": {"mode": mapper_mode, **_github_cfg(env or os.environ).public()},
            "models": gateway.connection_states(c.budget_cents, c.stopped, env or os.environ, transport_ready),
            "now": now.isoformat()}
