"""Measured system map: which action needs which permission and writes which register (#60).

The map is not drawn by hand. The test suite runs the real server; this pytest plugin notes, for
every successful request and every event consumer, the tables it inserted into, updated or deleted
from, the events it emitted and the permission its route demands.

    PYTHONPATH=scripts:. python -m pytest -p system_map --system-map ../../docs/blueprint/elupuu.json tests

Read it as evidence, not as a promise (AION review of #186):
- "writes" are only writes whose transaction COMMITTED; what was executed and then rolled back
  (a handler error, a lost lease, a savepoint) is counted apart as "rolled_back" attempts;
- "share" = calls that wrote the table in any way / successful calls, so an insert in one call and
  an update in the next make 1.0, not 0.5;
- it covers what the tests do. An action no test performs is listed with calls = 0.
"""

from __future__ import annotations

import collections
import contextvars
import functools
import inspect
import json
import re
import subprocess

import pytest

_WRITE = re.compile(r'^\s*(INSERT(?:\s+OR\s+\w+)?\s+INTO|UPDATE|DELETE\s+FROM)\s+"?(\w+)"?', re.I)
_OP = {"INSERT": "+", "UPDATE": "~", "DELETE": "-"}
# bookkeeping every request may touch: noise in a map of what the action means
_NOISE = {("UPDATE", "auth_sessions"), ("UPDATE", "devices"), ("INSERT", "tenant_counters"),
          ("UPDATE", "tenant_counters")}
# a consumer marks every event as seen; only an invocation that wrote more than this had an effect
_CONSUMER_BOOKKEEPING = {"event_inbox", "event_consumers"}


class Call:
    """One invocation of an action."""

    def __init__(self, key: str):
        self.key, self.ok = key, True
        self.committed: set[tuple[str, str]] = set()
        self.rolled_back: set[tuple[str, str]] = set()
        self.emitted: set[str] = set()

    def tables(self) -> set[str]:
        return {t for _, t in self.committed}


class Recorder:
    """Follows writes from the SQL statement to the COMMIT (or ROLLBACK) of its transaction.

    A statement belongs to the action running now, or, after the action's own code has returned
    (the commit of a consumer, the outbox rows written just before a commit), to the action that
    last used the same transaction."""

    def __init__(self):
        self.calls: list[Call] = []
        self.current: contextvars.ContextVar[Call | None] = contextvars.ContextVar("system_map", default=None)

    def attach(self, engine) -> None:
        """``engine``: one engine, or the Engine class for all of them."""
        from sqlalchemy import event

        def pending(conn) -> list:
            return conn.info.setdefault("system_map", [])

        @event.listens_for(engine, "after_cursor_execute")
        def _sql(conn, cursor, statement, params, context, many):
            m = _WRITE.match(statement)
            call = self.current.get() or conn.info.get("system_map_call")
            if not m:
                return
            op = m[1].split()[0].upper()
            if (op == "INSERT" or cursor.rowcount != 0) and (op, m[2]) not in _NOISE:
                if call is not None:
                    conn.info["system_map_call"] = call
                pending(conn).append((call, op, m[2]))      # None: nobody's yet, see ``consumer``

        def settle(conn, where: str, start: int = 0) -> None:
            rows = pending(conn)
            for call, op, table in rows[start:]:
                if call is not None:
                    getattr(call, where).add((op, table))
            del rows[start:]

        @event.listens_for(engine, "commit")
        def _commit(conn):
            settle(conn, "committed")
            conn.info.pop("system_map_call", None)
            conn.info.pop("system_map_savepoints", None)

        @event.listens_for(engine, "rollback")
        def _rollback(conn):
            settle(conn, "rolled_back")
            conn.info.pop("system_map_call", None)
            conn.info.pop("system_map_savepoints", None)

        # savepoints nest, and SQLAlchemy reports an automatic one without its name: keep a stack
        @event.listens_for(engine, "savepoint")
        def _savepoint(conn, name):
            conn.info.setdefault("system_map_savepoints", []).append(len(pending(conn)))

        @event.listens_for(engine, "release_savepoint")
        def _release_savepoint(conn, name, context):
            conn.info["system_map_savepoints"].pop()

        @event.listens_for(engine, "rollback_savepoint")
        def _rollback_savepoint(conn, name, context):
            settle(conn, "rolled_back", conn.info["system_map_savepoints"].pop())

    def start(self, key: str) -> tuple[Call, contextvars.Token]:
        call = Call(key)
        self.calls.append(call)
        return call, self.current.set(call)

    def consumer(self, name: str, fn):
        @functools.wraps(fn)
        def run(s, ev):
            call, token = self.start(f"CONSUMER {name} < {ev.type}")
            info = s.connection().info
            info["system_map_call"] = call                     # the commit comes after fn has returned
            # "event seen" was written just before the handler, in the same transaction
            info["system_map"] = [(c or call, op, table) for c, op, table in info.get("system_map", [])]
            try:
                return fn(s, ev)
            finally:
                self.current.reset(token)
        return run

    def summary(self) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for c in self.calls:
            consumer = c.key.startswith("CONSUMER")
            lost = {t for _, t in c.rolled_back} - _CONSUMER_BOOKKEEPING
            if not c.ok or (consumer and not c.tables() - _CONSUMER_BOOKKEEPING and not lost):
                continue                                       # refused request / event of no interest
            a = out.setdefault(c.key, {"calls": 0, "tables": collections.Counter(), "ops": {}, "events": set(),
                                       "rolled_back": collections.Counter()})
            a["rolled_back"].update(lost)
            if consumer and not c.committed:
                continue                                       # an attempt, not a successful call
            a["calls"] += 1
            a["tables"].update(c.tables())
            for op, table in c.committed:
                a["ops"].setdefault(table, set()).add(_OP[op])
            if "outbox_events" in c.tables():
                a["events"] |= c.emitted
        return out


REC = Recorder()


def pytest_addoption(parser):
    parser.addoption("--system-map", help="write the measured map to this JSON file")


def pytest_configure(config):
    if not config.getoption("--system-map"):
        return
    from fastapi.routing import APIRoute
    from sqlalchemy.engine import Engine

    import axar_pos.consumers  # noqa: F401  (registers the consumers)
    from axar_pos import events

    REC.attach(Engine)
    plain_handle = APIRoute.handle

    async def handle(self, scope, receive, send):
        if scope["method"] in ("GET", "HEAD"):
            return await plain_handle(self, scope, receive, send)
        call, token = REC.start(f"{scope['method']} {self.path}")
        call.ok = False

        async def watched(message):
            if message["type"] == "http.response.start":
                call.ok = message["status"] in (200, 201, 204)
            await send(message)

        try:
            await plain_handle(self, scope, receive, watched)
        finally:
            REC.current.reset(token)

    APIRoute.handle = handle
    for name, fn in list(events.CONSUMERS.items()):
        events.CONSUMERS[name] = REC.consumer(name, fn)
    plain_emit = events.emit

    def emit(s, **kw):
        call = REC.current.get()
        if call is not None:
            call.emitted.add(kw["type"])
        return plain_emit(s, **kw)

    events.emit = emit


def _permissions() -> dict[str, dict]:
    """Route -> realm and permission, read from the running application's own dependencies."""
    from axar_pos import auth, realms
    from axar_pos.api import create_app
    from axar_pos.auth import PERMISSIONS
    from axar_pos.config import Settings

    app = create_app(Settings(database_url="sqlite://", demo_identity=True))
    out = {}

    def walk(dep):
        for d in dep.dependencies:
            fn = d.call
            if getattr(fn, "__qualname__", "").endswith("need.<locals>.dep"):
                yield from (c.cell_contents for c in fn.__closure__ or () if isinstance(c.cell_contents, str))
            yield from walk(d)

    def named_in_source(fn, depth=3) -> str | None:
        """Office handlers ask inside the handler (``auth.require_admin``), sometimes through a
        helper: found by READING the source of the handler and of the functions it calls."""
        src = inspect.getsource(fn)
        if "require_admin(" in src:
            return "admin"
        cells = dict(zip(fn.__code__.co_freevars, (c.cell_contents for c in fn.__closure__ or ())))
        for prefix, name in re.findall(r"\b(auth\.)?(\w+)\(", src) if depth else ():
            callee = getattr(auth, name, None) if prefix else cells.get(name) or fn.__globals__.get(name)
            if callee is not fn and inspect.isfunction(callee) and callee.__module__.startswith("axar_pos") \
                    and (p := named_in_source(callee, depth - 1)):
                return p
        return None

    for r in app.router.routes:
        if not getattr(r, "path", "").startswith("/api/") or not hasattr(r, "dependant"):
            continue
        for method in r.methods:
            perms = sorted(set(walk(r.dependant))) or [p for p in [named_in_source(r.endpoint)] if p]
            out[f"{method} {r.path}"] = {
                "realm": realms.realm_of(method, r.path), "permission": perms[0] if perms else None,
                "roles": sorted(PERMISSIONS[perms[0]]) if perms else None}
    return out


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
    path = session.config.getoption("--system-map")
    if not path:
        return
    from axar_pos.models import Base

    actions = []
    perms = {k: v for k, v in _permissions().items() if not k.startswith(("GET", "HEAD"))}
    seen = REC.summary()
    for key in sorted(set(seen) | set(perms)):
        a = seen.get(key, {"calls": 0, "tables": {}, "ops": {}, "events": set(), "rolled_back": {}})
        row = {"action": key, **perms.get(key, {}), "calls": a["calls"],
               "writes": {t: {"op": "".join(sorted(a["ops"][t], key="+~-".index)), "share": round(n / a["calls"], 2)}
                          for t, n in sorted(a["tables"].items())},
               "events": sorted(a["events"])}
        if a["rolled_back"]:
            row["rolled_back"] = dict(sorted(a["rolled_back"].items()))
        actions.append(row)
    tables = {t.name: sorted({fk.column.table.name for fk in t.foreign_keys} - {t.name, "tenants"})
              for t in Base.metadata.sorted_tables}
    sha = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    with open(path, "w", encoding="utf-8") as fh:
        fh.write('{"format": "axar-system-map/2", "commit": "%s", "tests_exit": %d,\n"actions": [\n' % (sha, exitstatus))
        fh.write(",\n".join(json.dumps(a, ensure_ascii=False) for a in actions))
        fh.write('\n],\n"tables": {\n')
        fh.write(",\n".join(f"{json.dumps(k)}: {json.dumps(v)}" for k, v in tables.items()))
        fh.write("\n}}\n")
