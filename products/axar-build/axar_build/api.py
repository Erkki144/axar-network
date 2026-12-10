"""AXAR CONTROL CENTER API and page.

    AXAR_BUILD_DEV=1 uvicorn axar_build.api:app --host 127.0.0.1 --port 8090
"""

from __future__ import annotations

import base64
import binascii
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import select

from . import adapters, auth, gateway, queue
from .db import make_session_factory
from .models import AuditEvent, Task

STATIC = Path(__file__).parent / "static"
# AXAR SCOUT writes its knowledge store here (products/axar-scout); the control center only reads it.
SCOUT_INDEX = Path(__file__).resolve().parents[3] / "docs" / "discovery" / "scout" / "index.json"


class AttachmentBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    content_type: str = Field(default="application/octet-stream", max_length=100)
    data_base64: str


class CommandBody(BaseModel):
    text: str = Field(min_length=1, max_length=20000)
    project: str = Field(default="axar-pos", min_length=1, max_length=80, pattern=r"^[a-z0-9][a-z0-9-]*$")
    source: Literal["text", "voice"] = "text"
    depends_on: list[str] = Field(default_factory=list, max_length=20)
    attachments: list[AttachmentBody] = Field(default_factory=list)


class DependencyBody(BaseModel):
    depends_on: str


class CancelBody(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class StopBody(BaseModel):
    stopped: bool
    reason: str = Field(default="", max_length=500)


class BudgetBody(BaseModel):
    budget_cents: int = Field(ge=0, le=10_000_000)


class ModelCallBody(BaseModel):
    purpose: Literal["classify", "implement", "review", "architecture_review"]
    prompt: str = Field(min_length=1, max_length=50_000)
    model: str | None = Field(default=None, max_length=40)     # None = route by purpose
    max_output_tokens: int = Field(default=1024, ge=1, le=32_000)


class AgentBody(BaseModel):
    agent: Literal["gemini", "claude"]
    task: Literal["review", "audit", "ask"] = "ask"
    note: str = Field(default="", max_length=1000)


class ApprovalBody(BaseModel):
    gate: Literal["merge", "deploy", "paid_model"]
    decision: Literal["approved", "rejected"]
    note: str = Field(default="", max_length=1000)


def create_app(session_factory=None, mapper=None, clock=None, env=None, model_transport=None) -> FastAPI:
    env = env if env is not None else os.environ
    factory = session_factory or make_session_factory()
    mapper = mapper or adapters.github_from_env(env)
    now = clock or (lambda: datetime.now(timezone.utc))
    from .github_events import GithubConfig
    gh_cfg = GithubConfig.from_env(env)
    from .gateway import Gateway
    gw = Gateway(env, model_transport)        # no transport by default: no external model calls
    app = FastAPI(title="AXAR CONTROL CENTER", docs_url=None, redoc_url=None)
    app.state.session_factory, app.state.mapper = factory, mapper

    @app.exception_handler(queue.BuildError)
    async def _build_error(_req, e: queue.BuildError):
        return JSONResponse({"error": e.code, "detail": str(e)}, status_code=e.status)

    def who(authorization: str | None = Header(default=None)) -> auth.Who:
        token = authorization[7:] if authorization and authorization.lower().startswith("bearer ") else None
        w = auth.resolve(token, env)
        if w is None:
            raise queue.BuildError("sign in with a control-center token", "unauthorized", 401)
        return w

    def need(role: str):
        def dep(w: auth.Who = Depends(who)) -> auth.Who:
            if not w.at_least(role):
                with factory() as s:
                    queue.audit(s, now(), w.name, "access.refused", role_needed=role, role=w.role)
                    s.commit()
                raise queue.BuildError(f"{role} role required", "forbidden", 403)
            return w
        return dep

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.get("/")
    def page():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/api/me")
    def me(w: auth.Who = Depends(who)):
        return {"name": w.name, "role": w.role}

    @app.post("/api/commands", status_code=201)
    def post_command(body: CommandBody, request: Request, w: auth.Who = Depends(need("operator")),
                     idempotency_key: str = Header(min_length=8, max_length=80)):
        files = []
        for a in body.attachments:
            try:
                files.append(queue.AttachmentIn(a.name, a.content_type, base64.b64decode(a.data_base64, validate=True)))
            except (binascii.Error, ValueError):
                raise queue.BuildError(f"{a.name}: not valid base64", "bad_attachment")
        with factory() as s:
            t, created = queue.submit_command(s, mapper, now=now(), author=w.name, project=body.project,
                                              text=body.text, idempotency_key=idempotency_key, attachments=files,
                                              depends_on=body.depends_on, source=body.source)
            s.commit()
            out = queue.task_out(s, t, detail=True, cfg=gh_cfg)
        return JSONResponse(out, status_code=201 if created else 200)

    @app.get("/api/tasks")
    def list_tasks(state: str | None = None, w: auth.Who = Depends(need("viewer"))):
        with factory() as s:
            q = select(Task).order_by(Task.id.desc()).limit(200)
            if state:
                q = q.where(Task.state == state)
            return [queue.task_out(s, t, cfg=gh_cfg) for t in s.scalars(q)]

    @app.get("/api/tasks/{key}")
    def get_task(key: str, w: auth.Who = Depends(need("viewer"))):
        with factory() as s:
            return queue.task_out(s, queue.task_by_key(s, key), detail=True, cfg=gh_cfg)

    @app.post("/api/tasks/{key}/dependencies")
    def add_dep(key: str, body: DependencyBody, w: auth.Who = Depends(need("operator"))):
        with factory() as s:
            queue.add_dependency(s, now(), w.name, key, body.depends_on)
            s.commit()
            return queue.task_out(s, queue.task_by_key(s, key))

    @app.post("/api/tasks/{key}/cancel")
    def cancel(key: str, body: CancelBody, w: auth.Who = Depends(need("operator"))):
        with factory() as s:
            t = queue.cancel(s, now(), w.name, key, body.reason)
            s.commit()
            return queue.task_out(s, t)

    @app.post("/api/tasks/{key}/approvals", status_code=201)
    def approve(key: str, body: ApprovalBody, w: auth.Who = Depends(need("owner"))):
        with factory() as s:
            queue.record_approval(s, now(), w.name, key, body.gate, body.decision, body.note)
            s.commit()
            return queue.task_out(s, queue.task_by_key(s, key), detail=True, cfg=gh_cfg)

    @app.get("/api/status")
    def get_status(w: auth.Who = Depends(need("viewer"))):
        with factory() as s:
            out = queue.status(s, now(), mapper.mode, env, gw.transport_ready)
            s.commit()
            return out

    @app.get("/api/models/route")
    def model_route(purpose: str, task: str | None = None, w: auth.Who = Depends(need("viewer"))):
        with factory() as s:
            try:
                return gateway.route(s, env, purpose, task, gw.transport_ready)
            except gateway.ModelRefused as e:
                raise queue.BuildError(str(e), e.code)

    @app.post("/api/tasks/{key}/model-calls", status_code=201)
    def model_call(key: str, body: ModelCallBody, w: auth.Who = Depends(need("operator"))):
        """Calls a model for a task through the gateway (kill switch, approval, budget, redaction)."""
        with factory() as s:
            queue.task_by_key(s, key)
            model = body.model or gateway.route(s, env, body.purpose, key, gw.transport_ready)["model"]
            if model is None:
                raise queue.BuildError("no ready model for this purpose", "no_ready_model", 409)
            try:
                row, reply = gw.call(s, now(), w.name, model,
                                     gateway.ModelRequest(body.purpose, body.prompt,
                                                          max_output_tokens=body.max_output_tokens), key)
            except gateway.ModelRefused as e:
                raise queue.BuildError(str(e), e.code, 502 if e.code == "call_failed" else 409)
            return {"call": gateway.call_out(row), "text": reply.text}

    @app.post("/api/tasks/{key}/agents", status_code=201)
    def send_to_agent(key: str, body: AgentBody, w: auth.Who = Depends(need("operator")),
                      idempotency_key: str = Header(min_length=8, max_length=80)):
        """Posts `/gemini …` or `/claude …` on the task's GitHub thread; the agent relay picks it up.
        Durable and idempotent (queue.dispatch_agent). Live posting is off until AXAR_BUILD_AGENT_DISPATCH=1."""
        return queue.dispatch_agent(factory, mapper, now(), w.name, key, body.agent, body.task, body.note,
                                    idempotency_key, env.get("AXAR_BUILD_AGENT_DISPATCH") == "1")

    @app.put("/api/control/stop")
    def stop(body: StopBody, w: auth.Who = Depends(need("owner"))):
        with factory() as s:
            queue.set_stop(s, now(), w.name, body.stopped, body.reason)
            s.commit()
            return queue.status(s, now(), mapper.mode, env, gw.transport_ready)["control"]

    @app.put("/api/control/budget")
    def budget(body: BudgetBody, w: auth.Who = Depends(need("owner"))):
        with factory() as s:
            queue.set_budget(s, now(), w.name, body.budget_cents)
            s.commit()
            return queue.status(s, now(), mapper.mode, env, gw.transport_ready)["control"]

    @app.get("/api/audit")
    def audit_log(w: auth.Who = Depends(need("viewer"))):
        with factory() as s:
            rows = s.scalars(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(100))
            return [{"at": queue._aware(e.at).isoformat(), "actor": e.actor, "action": e.action,
                     "task": e.task_key, "detail": e.detail} for e in rows]

    @app.post("/api/github/webhook")
    async def github_webhook(request: Request):
        """Signed GitHub deliveries only. Disabled (503) until AXAR_BUILD_WEBHOOK_SECRET is set."""
        from . import github_events
        secret = gh_cfg.secret
        if not secret:
            raise queue.BuildError("webhook secret not configured", "webhook_disabled", 503)
        body = await request.body()
        if len(body) > 2_000_000:
            raise queue.BuildError("payload too large", "too_large", 413)
        if not github_events.verify_signature(secret, body, request.headers.get("X-Hub-Signature-256")):
            with factory() as s:
                queue.audit(s, now(), "github", "webhook.bad_signature")
                s.commit()
            raise queue.BuildError("bad signature", "bad_signature", 401)
        delivery = request.headers.get("X-GitHub-Delivery", "")[:80]
        event = request.headers.get("X-GitHub-Event", "")
        if not delivery or not event:
            raise queue.BuildError("missing delivery or event header", "bad_delivery")
        import json as _json
        try:
            payload = _json.loads(body)
        except ValueError:
            raise queue.BuildError("body is not JSON", "bad_delivery")
        with factory() as s:
            outcome = github_events.handle(s, now(), gh_cfg, event, delivery, payload)
            s.commit()
        return {"outcome": outcome}

    @app.get("/api/scout")
    def scout_runs(w: auth.Who = Depends(need("viewer"))):
        """Latest AXAR SCOUT analysis per application and the comparisons with AXAR ONE (read-only).
        The file is written by ``python -m axar_scout``; nothing here starts a browser."""
        import json as _json
        path = Path(env.get("AXAR_BUILD_SCOUT_INDEX") or SCOUT_INDEX)
        if not path.is_file():
            return {"available": False, "runs": [], "comparisons": []}
        try:
            data = _json.loads(path.read_text(encoding="utf-8"))
            latest: dict[str, dict] = {}
            for r in sorted(data.get("runs", []), key=lambda r: r["run_id"], reverse=True):
                latest.setdefault(r["target"], r)
            return {"available": True, "runs": list(latest.values()), "comparisons": data.get("comparisons", [])}
        except (ValueError, KeyError, TypeError):
            return {"available": False, "error": "SCOUT index is not readable", "runs": [], "comparisons": []}

    @app.post("/api/worker/run-once")
    def run_worker(w: auth.Who = Depends(need("operator"))):
        """Runs the zero-cost mock worker once, in-process (local demo only)."""
        from . import worker
        return worker.run_once(factory, f"mock@control-center:{w.name}", now, gw)

    return app


def __getattr__(name):            # lazy module-level `app` for uvicorn
    if name == "app":
        globals()["app"] = create_app()
        return globals()["app"]
    raise AttributeError(name)
