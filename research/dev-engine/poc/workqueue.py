"""AXAR dev-engine PoC: the smallest durable control plane for 24/7 agents.

One PostgreSQL table set, no broker, no workflow engine. It enforces deterministically what the
agents must never decide themselves:

- idempotent enqueue (same task key = same job);
- one holder per job via a lease that expires (agent crash or restart -> another worker continues);
- fencing token: a worker whose lease was taken over cannot complete or write results any more;
- one writer per git branch (a branch lease is part of the claim, so two agents never push to one branch);
- stop switch: one row stops every new claim at once;
- budget: paid model calls are refused unless the owner set a cap > 0 (default 0); every reservation
  has an identity, so a retried reservation is not charged twice;
- publication: the database fence does NOT fence an external push. A worker only records a durable
  publication INTENT (expected remote SHA -> new SHA, deterministic op id); a separate publisher
  with the only write token pushes with compare-and-swap and reconciles a lost answer by reading
  the remote, never by blind retry.

Review fixes after AION 18.12 (#60 comment 7824923054): an expired lease is dead even before a
takeover; claims and the stop switch are serialized on the control row (no same-branch race, no
claim slipping past a committed stop); spend amounts are positive and spent can never go negative.

Second review (AION 18.12, #60 comment 7826206278): the intent takes the branch from the job row,
never from the worker's claim object; a protected branch is never a job branch; the same op id
with another payload is refused, not silently kept; the publisher re-checks stop, fence and
branch when it DISPATCHES (not only when the intent was written) and holds a short publisher
lease so two publishers never push one op at the same time.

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
    paid_spent_cents bigint NOT NULL DEFAULT 0 CHECK (paid_spent_cents >= 0),
    CHECK (paid_spent_cents <= paid_budget_cents)
);
CREATE TABLE IF NOT EXISTS engine_spend (
    reservation_id text PRIMARY KEY,
    cents bigint NOT NULL CHECK (cents > 0)
);
CREATE TABLE IF NOT EXISTS engine_publications (
    op_id text PRIMARY KEY,                 -- job:fence:new_sha, the same on every retry
    job_id bigint NOT NULL,
    fence bigint NOT NULL,
    branch text NOT NULL,
    expected_sha text NOT NULL,             -- remote head the push is based on (CAS)
    new_sha text NOT NULL,
    state text NOT NULL DEFAULT 'intent' CHECK (state IN ('intent', 'published', 'conflict', 'stale')),
    publisher text,                         -- the one publisher dispatching it now (lease)
    publish_until timestamptz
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


class Conflict(Exception):
    pass


class Rejected(Exception):
    """A request the control plane refuses on principle (wrong branch, changed payload)."""


PROTECTED_BRANCHES = frozenset({"main", "master", "production"})


def branch_allowed(branch: str) -> bool:
    """Agents publish only to their own work branches; the owner-approved workflow owns the rest."""
    return bool(branch) and branch not in PROTECTED_BRANCHES and not branch.startswith(("release/", "refs/"))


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
    if not branch_allowed(branch):
        raise Rejected(f"branch {branch!r} is protected: agents never get a job on it")
    with conn.transaction():
        row = conn.execute(
            "INSERT INTO engine_jobs (task_key, branch) VALUES (%s, %s) ON CONFLICT (task_key) DO NOTHING RETURNING id",
            (task_key, branch)).fetchone()
        return row[0] if row else conn.execute("SELECT id FROM engine_jobs WHERE task_key=%s", (task_key,)).fetchone()[0]


def claim(conn, worker: str, lease: timedelta, max_attempts: int = 3) -> Claim | None:
    """Take the oldest available job: queued, or running with an expired lease (holder crashed)."""
    with conn.transaction():
        # FOR UPDATE on the one control row serializes claims with each other and with set_stop:
        # two claims for the same branch cannot both pass the NOT EXISTS check, and a claim either
        # commits before a stop or sees it.
        if conn.execute("SELECT stopped FROM engine_control WHERE id=1 FOR UPDATE").fetchone()[0]:
            raise Stopped("stop switch is on")
        # expired leases are failed over first; attempts bound a poison job
        conn.execute("UPDATE engine_jobs SET state='failed', holder=NULL WHERE state='running' "
                     "AND lease_until < clock_timestamp() AND attempts >= %s", (max_attempts,))
        row = conn.execute(
            """
            SELECT id FROM engine_jobs j
             WHERE (state = 'queued' OR (state = 'running' AND lease_until < clock_timestamp()))
               AND NOT EXISTS (SELECT 1 FROM engine_jobs o WHERE o.branch = j.branch AND o.state = 'running'
                               AND o.id <> j.id)   -- an expired holder on the branch is failed over first
             ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1
            """).fetchone()
        if row is None:
            return None
        r = conn.execute(
            "UPDATE engine_jobs SET state='running', holder=%s, lease_until=clock_timestamp()+%s, fence=fence+1, "
            "attempts=attempts+1 WHERE id=%s RETURNING id, task_key, branch, fence",
            (worker, lease, row[0])).fetchone()
        return Claim(*r)


def heartbeat(conn, c: Claim, lease: timedelta) -> None:
    with conn.transaction():
        n = conn.execute("UPDATE engine_jobs SET lease_until=clock_timestamp()+%s WHERE id=%s AND fence=%s AND state='running' "
                         "AND lease_until > clock_timestamp()",
                         (lease, c.job_id, c.fence)).rowcount
        if n != 1:
            raise LostLease(f"job {c.job_id}: fence {c.fence} is stale")


def complete(conn, c: Claim, result: str) -> None:
    """Only the current fence holder can finish; a stale worker's late result is refused."""
    with conn.transaction():
        n = conn.execute("UPDATE engine_jobs SET state='done', result=%s, holder=NULL WHERE id=%s AND fence=%s "
                         "AND state='running' AND lease_until > clock_timestamp()", (result, c.job_id, c.fence)).rowcount
        if n != 1:
            raise LostLease(f"job {c.job_id}: fence {c.fence} is stale")


def spend(conn, cents: int, reservation_id: str) -> None:
    """Reserve paid-model spend before the call. Default budget 0 refuses every paid call.
    The same reservation_id again is a retry: charged once; with another amount it is refused."""
    if not isinstance(cents, int) or isinstance(cents, bool) or cents <= 0:
        raise ValueError("cents must be a positive integer")
    with conn.transaction():
        conn.execute("SELECT 1 FROM engine_control WHERE id=1 FOR UPDATE")
        prev = conn.execute("SELECT cents FROM engine_spend WHERE reservation_id=%s", (reservation_id,)).fetchone()
        if prev:
            if prev[0] != cents:
                raise Conflict(f"reservation {reservation_id} was {prev[0]} cents, not {cents}")
            return
        n = conn.execute("UPDATE engine_control SET paid_spent_cents = paid_spent_cents + %s "
                         "WHERE id=1 AND paid_spent_cents + %s <= paid_budget_cents", (cents, cents)).rowcount
        if n != 1:
            raise BudgetExceeded(f"{cents} cents is over the owner's budget")
        conn.execute("INSERT INTO engine_spend (reservation_id, cents) VALUES (%s, %s)", (reservation_id, cents))


def set_stop(conn, stopped: bool) -> None:
    with conn.transaction():
        conn.execute("UPDATE engine_control SET stopped=%s WHERE id=1", (stopped,))


def intend_publish(conn, c: Claim, expected_sha: str, new_sha: str) -> str:
    """Worker side: durable intent, only while the lease is live and the engine is not stopped.
    Returns the op id the publisher pushes under. The worker never holds a write token.
    The branch comes from the job row; a claim object naming another branch is refused."""
    op = f"{c.job_id}:{c.fence}:{new_sha}"
    with conn.transaction():
        if conn.execute("SELECT stopped FROM engine_control WHERE id=1 FOR SHARE").fetchone()[0]:
            raise Stopped("stop switch is on: nothing new is published")
        row = conn.execute("SELECT branch FROM engine_jobs WHERE id=%s AND fence=%s AND state='running' "
                           "AND lease_until > clock_timestamp() FOR SHARE", (c.job_id, c.fence)).fetchone()
        if not row:
            raise LostLease(f"job {c.job_id}: fence {c.fence} is stale")
        branch = row[0]
        if c.branch != branch or not branch_allowed(branch):
            raise Rejected(f"job {c.job_id} owns branch {branch!r}, the claim names {c.branch!r}")
        conn.execute("INSERT INTO engine_publications (op_id, job_id, fence, branch, expected_sha, new_sha) "
                     "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (op_id) DO NOTHING",
                     (op, c.job_id, c.fence, branch, expected_sha, new_sha))
        have = conn.execute("SELECT job_id, fence, branch, expected_sha, new_sha FROM engine_publications "
                            "WHERE op_id=%s", (op,)).fetchone()
        if tuple(have) != (c.job_id, c.fence, branch, expected_sha, new_sha):
            raise Rejected(f"op {op} is already recorded with expected head {have[3]}, not {expected_sha}")
    return op


def dispatch(conn, op_id: str, publisher: str, lease: timedelta) -> tuple[str, str, str] | None:
    """Publisher side, right before the push: re-check everything NOW, not as it was at intent time.
    Returns (branch, expected_sha, new_sha) to push with compare-and-swap, or None when there is
    nothing to push by this publisher (already final, or another publisher holds it). An intent
    whose job was taken over (fence moved) becomes 'stale' and is never pushed; reconcile can still
    find out whether an earlier push of it landed. Stop raises Stopped."""
    with conn.transaction():
        if conn.execute("SELECT stopped FROM engine_control WHERE id=1 FOR SHARE").fetchone()[0]:
            raise Stopped("stop switch is on: nothing is pushed")
        row = conn.execute("SELECT job_id, fence, branch, expected_sha, new_sha, state, publisher, "
                           "publish_until > clock_timestamp() FROM engine_publications WHERE op_id=%s FOR UPDATE",
                           (op_id,)).fetchone()
        if row is None:
            raise KeyError(op_id)
        job_id, fence, branch, expected, new, state, holder, held = row
        if state != "intent":
            return None
        if holder is not None and held and holder != publisher:
            return None                    # another publisher is pushing it right now
        current = conn.execute(
            "SELECT 1 FROM engine_jobs WHERE id=%s AND fence=%s AND branch=%s AND "
            "(state='done' OR (state='running' AND lease_until > clock_timestamp()))",
            (job_id, fence, branch)).fetchone()
        if not current or not branch_allowed(branch):
            conn.execute("UPDATE engine_publications SET state='stale', publisher=NULL WHERE op_id=%s", (op_id,))
            return None
        conn.execute("UPDATE engine_publications SET publisher=%s, publish_until=clock_timestamp()+%s "
                     "WHERE op_id=%s", (publisher, lease, op_id))
        return branch, expected, new


def reconcile(conn, op_id: str, remote_sha: str) -> str:
    """Publisher side, after a push answer OR after a lost answer: decide from the remote head.
    remote == new      -> published (the push landed even if the answer was lost)
    remote == expected -> still 'intent': safe to push again with the same CAS
    anything else      -> conflict: someone else moved the branch; never force over it."""
    with conn.transaction():
        row = conn.execute("SELECT expected_sha, new_sha, state FROM engine_publications WHERE op_id=%s FOR UPDATE",
                           (op_id,)).fetchone()
        if row is None:
            raise KeyError(op_id)
        expected, new, state = row
        if state not in ("intent", "stale"):
            return state
        if state == "stale" and remote_sha != new:
            return state                   # never pushed again; only a landed earlier push counts
        nxt = "published" if remote_sha == new else "intent" if remote_sha == expected else "conflict"
        conn.execute("UPDATE engine_publications SET state=%s WHERE op_id=%s", (nxt, op_id))
        return nxt
