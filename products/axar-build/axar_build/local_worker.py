"""Opt-in single-task local Ollama patch worker for AXAR BUILD.

Uses the existing queue, kill switch, heartbeat, model ledger and HANDOFF.
Never writes the source checkout or executes model output. A patch is not DONE.
"""
from __future__ import annotations

import argparse
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from . import gateway, queue
from .db import make_session_factory
from .local_patch import (TASK, OllamaTransport, PatchRefused, make_patch, private_output,
                          prompt, read_source, save_proposal)
from .models import Attachment, Command, Control, Task

KIND = "local-ollama-patch"


def guard(s, now, worker, key, *, lock=False):
    # Lock both rows in a consistent order during final HANDOFF (PG). SQLite
    # still has Task's optimistic version guard; no DB transaction spans inference.
    c = select(Control).where(Control.id == 1)
    t = select(Task).where(Task.key == key)
    if lock:
        c, t = c.with_for_update(), t.with_for_update()
    control = s.scalar(c.execution_options(populate_existing=True))
    if control is None or control.stopped:
        raise queue.Stopped("local patch worker stopped")
    s.scalar(t.execution_options(populate_existing=True))
    return queue._held(s, now, worker, key)


def run_once(factory, *, task_key: str, repo: Path, commit: str, path: str, output: Path,
             env=None, now=None) -> dict:
    env = os.environ if env is None else env
    clock = now or (lambda: datetime.now(timezone.utc))
    if env.get("AXAR_BUILD_LOCAL_PATCH_ENABLED") != "1" or env.get("AXAR_BUILD_OLLAMA_LOCAL_ONLY_ACK") != "1":
        return {"status": "disabled", "reason": "owner must enable local patch worker and verify daemon cloud-off"}
    if not TASK.fullmatch(task_key):
        return {"status": "refused", "reason": "invalid explicit task key"}
    try:
        source = read_source(repo, commit, path)
        private_output(source.repo, output)
        transport = OllamaTransport(env.get("AXAR_BUILD_OLLAMA_URL", ""), env.get("AXAR_BUILD_OLLAMA_MODEL", ""))
    except (PatchRefused, OSError, ValueError) as exc:
        return {"status": "refused", "reason": str(exc) if isinstance(exc, PatchRefused) else "local preflight failed"}
    # Unique lease identity on every invocation, not merely a reusable hostname.
    worker = "local@" + uuid.uuid4().hex
    with factory() as s:
        try:
            if queue.control(s).stopped:
                return {"status": "stopped"}
            t = queue.lease_next(s, clock(), worker, only_key=task_key, branch_prefix="aion")
            if t is None:
                s.commit()
                return {"status": "not_ready", "task": task_key}
            queue.heartbeat(s, clock(), worker, KIND, task_key)
            s.commit()
        except queue.Stopped:
            s.rollback()
            return {"status": "stopped"}

    def checked_transport(method, url, headers, body):
        # Gateway commits its reservation before invoking transport. Re-check the
        # live task and stop switch before any request leaves this process.
        with factory() as session:
            guard(session, clock(), worker, task_key)
        return transport(method, url, headers, body)

    try:
        with factory() as s:
            t = guard(s, clock(), worker, task_key)
            if t.command_id is None or s.scalar(select(Attachment.id).where(Attachment.command_id == t.command_id).limit(1)):
                raise PatchRefused("local single-file mode requires a text command without attachments")
            command = s.get(Command, t.command_id).text
            system, payload = prompt(source, command)
            # Never routes to a paid provider or to an automatic fallback.
            row, reply = gateway.Gateway(env=env, transport=checked_transport).call(
                s, clock(), worker, "ollama", gateway.ModelRequest("implement", payload, system,
                                                                  max_output_tokens=8192), task_key)
            call_id = row.id
        patch = make_patch(source, reply.text)
        with factory() as s:
            guard(s, clock(), worker, task_key, lock=True)
            _, evidence = save_proposal(output, task_key, source, patch, call_id)
            queue.complete(s, clock(), worker, task_key, evidence, state="HANDOFF")
            queue.heartbeat(s, clock(), worker, KIND)
            s.commit()
        return {"status": "handoff", **evidence}
    except Exception as exc:  # noqa: BLE001 - bounded retry; never report success on failure
        # Never log model response/source; only known safe failure categories.
        reason = str(exc) if isinstance(exc, PatchRefused) else "local patch failed or lease lost"
        with factory() as s:
            try:
                queue.fail(s, clock(), worker, task_key, reason)
                queue.heartbeat(s, clock(), worker, KIND)
                s.commit()
            except queue.Conflict:
                s.rollback()  # another worker/cancellation owns the state now
                return {"status": "lease_lost", "task": task_key}
        return {"status": "failed", "task": task_key, "reason": reason}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--task", required=True)
    p.add_argument("--repo", required=True, type=Path)
    p.add_argument("--commit", required=True)
    p.add_argument("--file", required=True)
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args(argv)
    # Do not initialize a database while the owner opt-in is absent.
    if os.environ.get("AXAR_BUILD_LOCAL_PATCH_ENABLED") != "1" or os.environ.get("AXAR_BUILD_OLLAMA_LOCAL_ONLY_ACK") != "1":
        print(json.dumps({"status": "disabled"}))
        return 2
    result = run_once(make_session_factory(), task_key=args.task, repo=args.repo, commit=args.commit,
                      path=args.file, output=args.output)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "handoff" else 1


if __name__ == "__main__":
    raise SystemExit(main())
