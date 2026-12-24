"""Memory: one SQLite file on the owner's disk. Every action is an event (replayable, explainable, undoable)."""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS intents (
  id TEXT PRIMARY KEY, goal TEXT NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, intent_id TEXT, kind TEXT NOT NULL,
  capability TEXT, args TEXT, verdict TEXT, ok INTEGER, channel TEXT, model TEXT,
  explanation TEXT NOT NULL DEFAULT '', output TEXT, undo TEXT, undone INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS workflows (
  goal TEXT PRIMARY KEY, steps TEXT NOT NULL, uses INTEGER NOT NULL DEFAULT 0, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS failures (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, goal TEXT NOT NULL, capability TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS pending (
  id TEXT PRIMARY KEY, intent_id TEXT NOT NULL, capability TEXT NOT NULL, args TEXT NOT NULL,
  explanation TEXT NOT NULL, reason TEXT NOT NULL, status TEXT NOT NULL, created REAL NOT NULL);
"""


def _j(v) -> str | None:
    return None if v is None else json.dumps(v, ensure_ascii=False, sort_keys=True)


def _uj(v):
    return None if v is None else json.loads(v)


class Memory:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    # --- intents -----------------------------------------------------------------------------------------
    def add_intent(self, goal: str) -> str:
        iid = uuid.uuid4().hex[:12]
        with self.db:
            self.db.execute("INSERT INTO intents VALUES (?,?,?,?,?)", (iid, goal, "open", "", time.time()))
        return iid

    def intent(self, iid: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM intents WHERE id=?", (iid,)).fetchone()

    def intents(self, status: str | None = None) -> list[sqlite3.Row]:
        if status is None:
            return self.db.execute("SELECT * FROM intents ORDER BY created").fetchall()
        return self.db.execute("SELECT * FROM intents WHERE status=? ORDER BY created", (status,)).fetchall()

    def set_intent(self, iid: str, status: str, note: str = "") -> None:
        with self.db:
            self.db.execute("UPDATE intents SET status=?, note=? WHERE id=?", (status, note, iid))

    # --- events ------------------------------------------------------------------------------------------
    def log(self, kind: str, *, intent_id: str | None = None, capability: str | None = None, args: dict | None = None,
            verdict: str | None = None, ok: bool | None = None, channel: str | None = None, model: str | None = None,
            explanation: str = "", output=None, undo: dict | None = None) -> int:
        with self.db:
            cur = self.db.execute(
                "INSERT INTO events (ts,intent_id,kind,capability,args,verdict,ok,channel,model,explanation,output,undo)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (time.time(), intent_id, kind, capability, _j(args), verdict, None if ok is None else int(ok), channel,
                 model, explanation, _j(output), _j(undo)))
        return int(cur.lastrowid)

    def events(self, intent_id: str | None = None) -> list[dict]:
        if intent_id is None:
            rows = self.db.execute("SELECT * FROM events ORDER BY id").fetchall()
        else:
            rows = self.db.execute("SELECT * FROM events WHERE intent_id=? ORDER BY id", (intent_id,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            for k in ("args", "output", "undo"):
                d[k] = _uj(d[k])
            out.append(d)
        return out

    def done_actions(self, intent_id: str) -> list[dict]:
        return [e for e in self.events(intent_id) if e["kind"] == "act" and e["ok"] == 1 and not e["undone"]]

    def undoable(self, n: int) -> list[dict]:
        rows = self.db.execute(
            "SELECT * FROM events WHERE undo IS NOT NULL AND undone=0 AND ok=1 ORDER BY id DESC LIMIT ?", (n,)).fetchall()
        return [{**dict(r), "undo": _uj(r["undo"]), "args": _uj(r["args"])} for r in rows]

    def mark_undone(self, event_id: int) -> None:
        with self.db:
            self.db.execute("UPDATE events SET undone=1 WHERE id=?", (event_id,))

    # --- compiled workflows ------------------------------------------------------------------------------
    def save_workflow(self, goal: str, steps: list[dict]) -> None:
        with self.db:
            self.db.execute("INSERT INTO workflows (goal,steps,uses,updated) VALUES (?,?,0,?) "
                            "ON CONFLICT(goal) DO UPDATE SET steps=excluded.steps, updated=excluded.updated",
                            (goal, _j(steps), time.time()))

    def workflow(self, goal: str) -> list[dict] | None:
        r = self.db.execute("SELECT steps FROM workflows WHERE goal=?", (goal,)).fetchone()
        return None if r is None else _uj(r["steps"])

    def used_workflow(self, goal: str) -> None:
        with self.db:
            self.db.execute("UPDATE workflows SET uses=uses+1 WHERE goal=?", (goal,))

    def drop_workflow(self, goal: str) -> None:
        with self.db:
            self.db.execute("DELETE FROM workflows WHERE goal=?", (goal,))

    def workflows(self) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT goal, uses FROM workflows ORDER BY goal").fetchall()]

    # --- failures (the library of lessons) --------------------------------------------------------------
    def fail(self, goal: str, capability: str | None, error: str) -> None:
        with self.db:
            self.db.execute("INSERT INTO failures (ts,goal,capability,error) VALUES (?,?,?,?)",
                            (time.time(), goal, capability, error))

    def failures(self, goal: str | None = None) -> list[dict]:
        if goal is None:
            return [dict(r) for r in self.db.execute("SELECT * FROM failures ORDER BY id").fetchall()]
        return [dict(r) for r in self.db.execute("SELECT * FROM failures WHERE goal=? ORDER BY id", (goal,)).fetchall()]

    # --- actions waiting for the owner ------------------------------------------------------------------
    def add_pending(self, intent_id: str, capability: str, args: dict, explanation: str, reason: str) -> str:
        pid = uuid.uuid4().hex[:12]
        with self.db:
            self.db.execute("INSERT INTO pending VALUES (?,?,?,?,?,?,?,?)",
                            (pid, intent_id, capability, _j(args), explanation, reason, "waiting", time.time()))
        return pid

    def pending(self, status: str = "waiting") -> list[dict]:
        rows = self.db.execute("SELECT * FROM pending WHERE status=? ORDER BY created", (status,)).fetchall()
        return [{**dict(r), "args": _uj(r["args"])} for r in rows]

    def pending_one(self, pid: str) -> dict | None:
        r = self.db.execute("SELECT * FROM pending WHERE id=?", (pid,)).fetchone()
        return None if r is None else {**dict(r), "args": _uj(r["args"])}

    def set_pending(self, pid: str, status: str) -> None:
        with self.db:
            self.db.execute("UPDATE pending SET status=? WHERE id=?", (status, pid))
