"""AXAR dev-engine PoC: the smallest durable control plane for 24/7 agents.

One PostgreSQL table set, no broker, no workflow engine. It enforces deterministically what the
agents must never decide themselves:

- idempotent enqueue (same task key = same job);
- one holder per job via a lease that expires (agent crash or restart -> another worker continues);
- fencing token: a worker whose lease was taken over cannot complete or write results any more;
- one writer per git branch (a branch lease is part of the claim, so two agents never push to one branch);
- stop switch: one row stops every new claim at once;
- budget: paid model calls are refused unless the owner set a cap > 0 (default 0).

Agents (Claude Code, Codex, OpenHands, Aider ...) are interchangeable workers on top of this.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

import psycopg

SCHEMA = """
CREATE TABLE IF NOT EXISTS engine_control (
    id int PRIMARY KEY CHECK (id = 1),
    stopped boolean NOT NULL DEFAULT false,
    paid_budget_cents bigint NOT NULL DEFAULT 0 CHECK (paid_budget_cents >= 0),
    paid_spent_cents bigint NOT NULL DEFAULT 0,
    CHECK (paid_spent_cents <= paid_budget_cents)
);
INSERT INTO engine_control (id) VALUES (1) ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS engine_jobs (
    id bigserial PRIMARY KEY,
    task_key text NOT NULL UNIQUE,
    branch text NOT NULL,
    state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued', 'running', 'done', 'failed')),
    holder text,
    lease_until timestamptz,
    fence bigint NOT NULL DEFAULT 0,
    attempts int NOT NULL DEFAULT 0,
    result text
);
-- one running job per branch: the database, not the agent, keeps two writers apart
CREATE UNIQUE INDEX IF NOT EXISTS engine_one_writer_per_branch ON engine_jobs (branch) WHERE state = 'running';
"""


class Stopped(Exception):
    pass


class LostLease(Exception):
    pass


class BudgetExceeded(Exception):
    pass


@dataclass
class Claim:
    job_id: int
    task_key: str
    branch: str
    fence: int


def setup(conn: psycopg.Connection) -> None:
    with conn.transaction():
        conn.execute(SCHEMA)


def enqueue(conn, task_key: str, branch: str) -> int:
    with conn.transaction():
        row = conn.execute(
            "INSERT INTO engine_jobs (task_key, branch) VALUES (%s, %s) ON CONFLICT (task_key) DO NOTHING RETURNING id",
            (task_key, branch)).fetchone()
        return row[0] if row else conn.execute("SELECT id FROM engine_jobs WHERE task_key=%s", (task_key,)).fetchone()[0]


def claim(conn, worker: str, lease: timedelta, max_attempts: int = 3) -> Claim | None:
    """Take the oldest available job: queued, or running with an expired lease (holder crashed)."""
    with conn.transaction():
        if conn.execute("SELECT stopped FROM engine_control WHERE id=1").fetchone()[0]:
            raise Stopped("stop switch is on")
        # expired leases are failed over first; attempts bound a poison job
        conn.execute("UPDATE engine_jobs SET state='failed', holder=NULL WHERE state='running' "
                     "AND lease_until < now() AND attempts >= %s", (max_attempts,))
        row = conn.execute(
            """
            SELECT id FROM engine_jobs j
             WHERE (state = 'queued' OR (state = 'running' AND lease_until < now()))
               AND NOT EXISTS (SELECT 1 FROM engine_jobs o WHERE o.branch = j.branch AND o.state = 'running'
                               AND o.id <> j.id)   -- an expired holder on the branch is failed over first
             ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1
            """).fetchone()
        if row is None:
            return None
        r = conn.execute(
            "UPDATE engine_jobs SET state='running', holder=%s, lease_until=now()+%s, fence=fence+1, "
            "attempts=attempts+1 WHERE id=%s RETURNING id, task_key, branch, fence",
            (worker, lease, row[0])).fetchone()
        return Claim(*r)


def heartbeat(conn, c: Claim, lease: timedelta) -> None:
    with conn.transaction():
        n = conn.execute("UPDATE engine_jobs SET lease_until=now()+%s WHERE id=%s AND fence=%s AND state='running'",
                         (lease, c.job_id, c.fence)).rowcount
        if n != 1:
            raise LostLease(f"job {c.job_id}: fence {c.fence} is stale")


def complete(conn, c: Claim, result: str) -> None:
    """Only the current fence holder can finish; a stale worker's late result is refused."""
    with conn.transaction():
        n = conn.execute("UPDATE engine_jobs SET state='done', result=%s, holder=NULL WHERE id=%s AND fence=%s "
                         "AND state='running'", (result, c.job_id, c.fence)).rowcount
        if n != 1:
            raise LostLease(f"job {c.job_id}: fence {c.fence} is stale")


def spend(conn, cents: int) -> None:
    """Reserve paid-model spend before the call. Default budget 0 refuses every paid call."""
    with conn.transaction():
        n = conn.execute("UPDATE engine_control SET paid_spent_cents = paid_spent_cents + %s "
                         "WHERE id=1 AND paid_spent_cents + %s <= paid_budget_cents", (cents, cents)).rowcount
        if n != 1:
            raise BudgetExceeded(f"{cents} cents is over the owner's budget")


def set_stop(conn, stopped: bool) -> None:
    with conn.transaction():
        conn.execute("UPDATE engine_control SET stopped=%s WHERE id=1", (stopped,))
