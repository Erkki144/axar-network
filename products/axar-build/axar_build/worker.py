"""Zero-cost deterministic worker.

Takes the next ready task, sends a heartbeat, asks the built-in `mock-local`
adapter (through the model gateway, so the call is in the ledger) for a structured handoff, and leaves the task in HANDOFF on its branch
`claude/axb-NNNN`. The result is marked `simulated: true`: this worker writes no
code and opens no pull request. A pull request on that branch (by a person or a
runner) moves the task on through the GitHub webhook.

    python -m axar_build.worker --once            # one task
    python -m axar_build.worker --loop --idle 5   # until stopped (Ctrl+C or kill switch)
"""

from __future__ import annotations

import argparse
import json
import socket
import time
from datetime import datetime, timezone

from . import gateway, queue
from .db import make_session_factory
from .models import Command


def run_once(factory, worker_id: str, now=None, gw: gateway.Gateway | None = None) -> dict:
    now_fn = now or (lambda: datetime.now(timezone.utc))
    gw = gw or gateway.Gateway()
    with factory() as s:
        queue.heartbeat(s, now_fn(), worker_id, "mock-local")
        try:
            t = queue.lease_next(s, now_fn(), worker_id)
        except queue.Stopped as e:
            s.commit()
            return {"status": "stopped", "reason": str(e)}
        s.commit()
        if t is None:
            return {"status": "idle"}
        key = t.key
        text = s.get(Command, t.command_id).text if t.command_id else t.title
    with factory() as s:
        queue.heartbeat(s, now_fn(), worker_id, "mock-local", key)
        try:
            _, reply = gw.call(s, now_fn(), worker_id, gateway.MOCK, gateway.ModelRequest("classify", text), key)
            handoff = json.loads(reply.text)
            queue.complete(s, now_fn(), worker_id, key, handoff, state="HANDOFF")
        except Exception as e:                      # noqa: BLE001 - bounded retry via fail()
            s.rollback()
            queue.fail(s, now_fn(), worker_id, key, str(e))
        queue.heartbeat(s, now_fn(), worker_id, "mock-local")
        s.commit()
    return {"status": "done", "task": key}


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--once", action="store_true")
    p.add_argument("--loop", action="store_true")
    p.add_argument("--idle", type=float, default=5.0)
    p.add_argument("--worker-id", default=f"mock@{socket.gethostname()}")
    a = p.parse_args(argv)
    factory = make_session_factory()
    while True:
        r = run_once(factory, a.worker_id)
        print(r, flush=True)
        if a.once or not a.loop or r["status"] == "stopped":
            return
        if r["status"] == "idle":
            time.sleep(a.idle)


if __name__ == "__main__":
    main()
