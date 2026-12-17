"""Measured system map: which action needs which permission and writes which register (#60).

The map is not drawn by hand. The test suite runs the real server; this pytest plugin notes, for
every successful request and every event consumer, the tables it inserted into, updated or deleted
from, the events it emitted and the permission its route demands.

    PYTHONPATH=scripts:. python -m pytest -p system_map --system-map ../../docs/blueprint/elupuu.json tests

Read it as evidence, not as a promise: "share" is how often the table was written among the
action's successful test calls, and an action no test performs is listed with calls = 0.
"""

from __future__ import annotations

import collections
import contextvars
import functools
import inspect
import json
import re
import subprocess
import threading

import pytest

_current: contextvars.ContextVar[set | None] = contextvars.ContextVar("system_map", default=None)
_seen: dict[str, dict] = collections.defaultdict(lambda: {"calls": 0, "hits": collections.Counter()})
_lock = threading.Lock()
_WRITE = re.compile(r'^\s*(INSERT(?:\s+OR\s+\w+)?\s+INTO|UPDATE|DELETE\s+FROM)\s+"?(\w+)"?', re.I)
_OP = {"INSERT": "+", "UPDATE": "~", "DELETE": "-"}
# bookkeeping every request may touch: noise in a map of what the action means
_NOISE = {("UPDATE", "auth_sessions"), ("UPDATE", "devices"), ("INSERT", "tenant_counters"),
          ("UPDATE", "tenant_counters")}


def pytest_addoption(parser):
    parser.addoption("--system-map", help="write the measured map to this JSON file")


def _note(key: str, hits: set) -> None:
    with _lock:
        _seen[key]["calls"] += 1
        _seen[key]["hits"].update(hits - _NOISE)


def pytest_configure(config):
    if not config.getoption("--system-map"):
        return
    from fastapi.routing import APIRoute
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    import axar_pos.consumers  # noqa: F401  (registers the consumers)
    from axar_pos import events

    @event.listens_for(Engine, "after_cursor_execute")
    def _sql(conn, cursor, statement, params, context, many):
        hits = _current.get()
        m = _WRITE.match(statement) if hits is not None else None
        if m:
            op = m[1].split()[0].upper()
            if op == "INSERT" or cursor.rowcount != 0:
                hits.add((op, m[2]))

    plain_handle = APIRoute.handle

    async def handle(self, scope, receive, send):
        hits: set = set()
        status = {}

        async def watched(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            await send(message)

        token = _current.set(hits)
        try:
            await plain_handle(self, scope, receive, watched)
        finally:
            _current.reset(token)
            if status.get("code") in (200, 201, 204):
                _note(f"{scope['method']} {self.path}", hits)

    APIRoute.handle = handle

    def watch_consumer(name, fn):
        @functools.wraps(fn)
        def run(s, ev):
            hits: set = set()
            token = _current.set(hits)
            try:
                result = fn(s, ev)
                s.flush()
                return result
            finally:
                _current.reset(token)
                if hits:
                    _note(f"CONSUMER {name} < {ev.type}", hits)
        return run

    for name, fn in list(events.CONSUMERS.items()):
        events.CONSUMERS[name] = watch_consumer(name, fn)

    plain_emit = events.emit

    def emit(s, **kw):
        hits = _current.get()
        if hits is not None:
            hits.add(("EMIT", kw["type"]))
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
    perms = _permissions()
    for key in sorted(set(_seen) | {k for k in perms if not k.startswith(("GET", "HEAD"))}):
        if key.startswith(("GET", "HEAD")):
            continue
        d = _seen.get(key, {"calls": 0, "hits": {}})
        writes: dict[str, dict] = {}
        for (op, table), n in d["hits"].items():
            if op == "EMIT":
                continue
            w = writes.setdefault(table, {"ops": set(), "n": 0})
            w["ops"].add(_OP[op])
            w["n"] = max(w["n"], n)
        actions.append({"action": key, **perms.get(key, {}), "calls": d["calls"],
                        "writes": {t: {"op": "".join(sorted(w["ops"], key="+~-".index)),
                                       "share": round(w["n"] / d["calls"], 2)} for t, w in sorted(writes.items())},
                        "events": sorted(t for op, t in d["hits"] if op == "EMIT")})
    tables = {t.name: sorted({fk.column.table.name for fk in t.foreign_keys} - {t.name, "tenants"})
              for t in Base.metadata.sorted_tables}
    sha = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    with open(path, "w", encoding="utf-8") as fh:
        fh.write('{"format": "axar-system-map/1", "commit": "%s", "tests_exit": %d,\n"actions": [\n' % (sha, exitstatus))
        fh.write(",\n".join(json.dumps(a, ensure_ascii=False) for a in actions))
        fh.write('\n],\n"tables": {\n')
        fh.write(",\n".join(f"{json.dumps(k)}: {json.dumps(v)}" for k, v in tables.items()))
        fh.write("\n}}\n")
