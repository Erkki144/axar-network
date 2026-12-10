"""AXAR BUILD control-plane storage.

Developer control plane only: no POS/OFFICE tenant data, no tenant credentials.
GitHub stays canonical for code and issues; this database keeps runtime state
(commands, the durable task queue, leases, heartbeats, approvals, audit).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    event,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column


class Base(DeclarativeBase):
    pass


# Task states follow products/axar-pos/docs/BUILD_HANDOFF.md. HANDOFF = triaged, waiting for an
# implementation runner to open a PR on the task's branch (the zero-cost worker stops here).
# QUARANTINED = merged on GitHub without an owner approval bound to that PR and SHA: dependants
# stay blocked until a person resolves it.
TASK_STATES = ("BACKLOG", "READY", "IMPLEMENTING", "HANDOFF", "CI_CHECK", "INDEPENDENT_REVIEW", "HUMAN_APPROVAL",
               "QUARANTINED", "DONE", "FAILED", "CANCELLED")
TERMINAL = ("DONE", "FAILED", "CANCELLED")


class Command(Base):
    """One message from the command inbox, exactly as received (after secret redaction)."""
    __tablename__ = "commands"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(80), unique=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    author: Mapped[str] = mapped_column(String(80))
    project: Mapped[str] = mapped_column(String(80))
    text: Mapped[str] = mapped_column(Text)
    redactions: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str] = mapped_column(String(20), default="text")      # text | voice
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Attachment(Base):
    __tablename__ = "attachments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    command_id: Mapped[int] = mapped_column(ForeignKey("commands.id"))
    name: Mapped[str] = mapped_column(String(200))
    content_type: Mapped[str] = mapped_column(String(100))
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    data: Mapped[bytes] = mapped_column(LargeBinary)


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(20), unique=True)            # durable id: AXB-0001
    command_id: Mapped[int | None] = mapped_column(ForeignKey("commands.id"), nullable=True)
    project: Mapped[str] = mapped_column(String(80))
    title: Mapped[str] = mapped_column(String(200))
    state: Mapped[str] = mapped_column(String(30), default="READY")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    lease_owner: Mapped[str | None] = mapped_column(String(80), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    github_issue: Mapped[int | None] = mapped_column(Integer, nullable=True)
    github_mode: Mapped[str | None] = mapped_column(String(20), nullable=True)   # dry_run | live
    branch: Mapped[str | None] = mapped_column(String(120), nullable=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __mapper_args__ = {"version_id_col": version}


class TaskDependency(Base):
    __tablename__ = "task_dependencies"
    __table_args__ = (UniqueConstraint("task_id", "depends_on_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"))
    depends_on_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"))


class Approval(Base):
    """A human decision on a gate. Recording an approval never merges, deploys or pays by itself."""
    __tablename__ = "approvals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"))
    gate: Mapped[str] = mapped_column(String(30))           # merge | deploy | paid_model
    decision: Mapped[str] = mapped_column(String(10))       # approved | rejected
    by: Mapped[str] = mapped_column(String(80))
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TaskLink(Base):
    """The task's pull request on GitHub (one per task). GitHub stays canonical; this is the mapping."""
    __tablename__ = "task_links"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), unique=True)
    repo: Mapped[str] = mapped_column(String(200))
    pr_number: Mapped[int] = mapped_column(Integer)
    pr_url: Mapped[str] = mapped_column(String(300))
    pr_author: Mapped[str] = mapped_column(String(80))
    branch: Mapped[str] = mapped_column(String(200))
    base_ref: Mapped[str] = mapped_column(String(200))
    head_sha: Mapped[str] = mapped_column(String(64))
    pr_updated_at: Mapped[str] = mapped_column(String(40), default="")   # GitHub's ISO time: orders deliveries
    failed_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)  # a red head counts one attempt
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint("repo", "pr_number"),)


class CheckResult(Base):
    """One finished check run on one exact head SHA (append-only; a re-run is a new row)."""
    __tablename__ = "check_results"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    check_run_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"))
    head_sha: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(200))
    conclusion: Mapped[str] = mapped_column(String(30))
    completed_at: Mapped[str] = mapped_column(String(40))     # GitHub's ISO time: latest result per name wins
    url: Mapped[str] = mapped_column(String(300))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PrReview(Base):
    """A submitted review bound to the commit it reviewed. `dismissed` is the only field that changes."""
    __tablename__ = "pr_reviews"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    review_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"))
    reviewer: Mapped[str] = mapped_column(String(80))
    state: Mapped[str] = mapped_column(String(30))            # approved | changes_requested | commented
    commit_id: Mapped[str] = mapped_column(String(64))
    submitted_at: Mapped[str] = mapped_column(String(40))
    dismissed: Mapped[bool] = mapped_column(Boolean, default=False)


class MergeBinding(Base):
    """A merge approval is valid only for this exact PR and head SHA."""
    __tablename__ = "merge_bindings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    approval_id: Mapped[int] = mapped_column(ForeignKey("approvals.id"), unique=True)
    pr_number: Mapped[int] = mapped_column(Integer)
    head_sha: Mapped[str] = mapped_column(String(64))


class AgentDispatch(Base):
    """A durable intent to ask an agent to work on a task (AION review of #108).

    Written and committed BEFORE the GitHub comment is posted, with a unique request key and a unique
    ``active`` slot per (task, agent): a double click, two concurrent requests or a retry after a crash
    can never post twice. The comment carries ``<!-- axar-dispatch:<id> -->`` so an ambiguous send
    (timeout after GitHub accepted, crash before the local commit) is reconciled by finding that marker
    before anything is posted again.

    status: pending -> sent | refused | ambiguous (-> sent after reconcile)."""
    __tablename__ = "agent_dispatches"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    request_key: Mapped[str] = mapped_column(String(80), unique=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"))
    agent: Mapped[str] = mapped_column(String(20))
    task: Mapped[str] = mapped_column(String(20))
    number: Mapped[int] = mapped_column(Integer)
    body: Mapped[str] = mapped_column(Text)
    active: Mapped[str | None] = mapped_column(String(60), unique=True, nullable=True)  # "<task_id>:<agent>" while open or sent within the cooldown
    status: Mapped[str] = mapped_column(String(12), default="pending")
    comment_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    actor: Mapped[str] = mapped_column(String(80))
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AgentMessage(Base):
    """An answer an AI agent (Gemini, Claude, AION/Codex) posted on the task's GitHub issue or PR.
    Only the redacted excerpt is kept; GitHub stays canonical."""
    __tablename__ = "agent_messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"))
    comment_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    agent: Mapped[str] = mapped_column(String(20))
    author: Mapped[str] = mapped_column(String(80))
    hop: Mapped[int] = mapped_column(Integer, default=0)
    url: Mapped[str] = mapped_column(String(300), default="")
    handoff_to: Mapped[str | None] = mapped_column(String(20), nullable=True)
    handoff_note: Mapped[str] = mapped_column(Text, default="")
    excerpt: Mapped[str] = mapped_column(Text, default="")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class WebhookDelivery(Base):
    """Every GitHub delivery id is processed once; a redelivery is acknowledged and ignored."""
    __tablename__ = "webhook_deliveries"
    delivery_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    event: Mapped[str] = mapped_column(String(40))
    outcome: Mapped[str] = mapped_column(String(80))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Heartbeat(Base):
    __tablename__ = "worker_heartbeats"
    worker_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    kind: Mapped[str] = mapped_column(String(40))
    task_key: Mapped[str | None] = mapped_column(String(20), nullable=True)
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Control(Base):
    """Single-row switches: kill switch and the paid-model budget (default zero)."""
    __tablename__ = "control"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    stopped: Mapped[bool] = mapped_column(Boolean, default=False)
    stop_reason: Mapped[str] = mapped_column(Text, default="")
    budget_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    spent_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditEvent(Base):
    """Append-only log of every state change and every refused action."""
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actor: Mapped[str] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(60))
    task_key: Mapped[str | None] = mapped_column(String(20), nullable=True)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)


class ModelCall(Base):
    """One request through the model gateway. Stores a hash of the (redacted) prompt, never the prompt.

    status: reserved -> ok | failed, or refused (never sent). The estimate is reserved against the budget
    before the call and replaced by the actual cost afterwards."""
    __tablename__ = "model_calls"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_key: Mapped[str | None] = mapped_column(String(20), nullable=True)
    actor: Mapped[str] = mapped_column(String(80))
    model: Mapped[str] = mapped_column(String(40))
    purpose: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(12))
    reason: Mapped[str] = mapped_column(Text, default="")
    prompt_sha256: Mapped[str] = mapped_column(String(64))
    redactions: Mapped[int] = mapped_column(Integer, default=0)
    reserved_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    cost_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    simulated: Mapped[bool] = mapped_column(Boolean, default=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AppendOnlyViolation(RuntimeError):
    pass


@event.listens_for(Session, "before_flush")
def _append_only(session, _ctx, _instances):
    for obj in list(session.dirty) + list(session.deleted):
        if isinstance(obj, (AuditEvent, Approval, Command, Attachment, CheckResult, MergeBinding, AgentMessage)) and (
                obj in session.deleted or session.is_modified(obj)):
            raise AppendOnlyViolation(f"{type(obj).__name__} rows are append-only")
