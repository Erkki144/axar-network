"""Model gateway: one door for every model call (Claude, Gemini, OpenAI, Ollama, mock-local).

Rules enforced here, in this order, before anything leaves the machine:

1. kill switch off;
2. the model is fully configured: credential, model id (owner-chosen, never hard-coded) and, for paid
   models, a price per million tokens (owner-set, never guessed);
3. a paid call needs a task and the owner's latest `paid_model` decision on that task to be `approved`;
4. the worst-case cost (estimated input + max output) is RESERVED against the budget under a row lock
   before the call; if it does not fit, the call is refused. Afterwards the reservation is replaced by the
   real cost. A failed call keeps its reservation charged (the provider may still bill it);
5. the prompt is redacted first; only its hash is stored;
6. a transport must be injected. This build ships NO network transport: provider adapters are proven
   against recorded responses only. External calls stay off until the owner approves keys and a budget
   and a live transport is added in its own reviewed PR.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Mapping
from urllib.parse import urlparse

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .models import Approval, Control, ModelCall, Task
from .redact import redact

Transport = Callable[[str, str, dict, dict], tuple[int, dict]]
PURPOSES = ("classify", "implement", "review", "architecture_review")


class ModelRefused(Exception):
    def __init__(self, code: str, msg: str, call_id: int | None = None):
        super().__init__(msg)
        self.code, self.call_id = code, call_id


@dataclass(frozen=True)
class ModelRequest:
    purpose: str
    prompt: str
    system: str = ""
    max_output_tokens: int = 1024


@dataclass
class ModelReply:
    text: str
    input_tokens: int
    output_tokens: int
    simulated: bool = False
    raw_model: str = ""


# ------------------------------------------------------------------ providers


@dataclass(frozen=True)
class Provider:
    name: str
    paid: bool
    key_env: str | None            # credential env var NAME; the value never appears in output
    role: str
    build: Callable[[str, str | None, ModelRequest, Mapping], tuple[str, dict, dict]] = field(repr=False)
    parse: Callable[[dict], ModelReply] = field(repr=False)

    @property
    def model_env(self) -> str:
        return f"AXAR_BUILD_{self.name.upper().replace('-', '_')}_MODEL"

    @property
    def price_env(self) -> str:
        return f"AXAR_BUILD_PRICE_{self.name.upper().replace('-', '_')}"


def _anthropic_build(model, key, req, env):
    body = {"model": model, "max_tokens": req.max_output_tokens,
            "messages": [{"role": "user", "content": req.prompt}]}
    if req.system:
        body["system"] = req.system
    return ("https://api.anthropic.com/v1/messages",
            {"x-api-key": key, "anthropic-version": "2023-06-01"}, body)


def _anthropic_parse(d):
    text = "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text")
    u = d.get("usage", {})
    return ModelReply(text, int(u.get("input_tokens", 0)), int(u.get("output_tokens", 0)), raw_model=d.get("model", ""))


def _openai_build(model, key, req, env):
    msgs = ([{"role": "system", "content": req.system}] if req.system else []) + [
        {"role": "user", "content": req.prompt}]
    return ("https://api.openai.com/v1/chat/completions", {"Authorization": f"Bearer {key}"},
            {"model": model, "messages": msgs, "max_completion_tokens": req.max_output_tokens})


def _openai_parse(d):
    u = d.get("usage", {})
    return ModelReply(d["choices"][0]["message"].get("content") or "", int(u.get("prompt_tokens", 0)),
                      int(u.get("completion_tokens", 0)), raw_model=d.get("model", ""))


def _gemini_build(model, key, req, env):
    if not re.fullmatch(r"[\w.-]+", model):
        raise ModelRefused("bad_model_id", "model id may contain only letters, digits, '.', '_' and '-'")
    body = {"contents": [{"role": "user", "parts": [{"text": req.prompt}]}],
            "generationConfig": {"maxOutputTokens": req.max_output_tokens}}
    if req.system:
        body["systemInstruction"] = {"parts": [{"text": req.system}]}
    return (f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            {"x-goog-api-key": key}, body)


def _gemini_parse(d):
    parts = d["candidates"][0]["content"].get("parts", [])
    u = d.get("usageMetadata", {})
    return ModelReply("".join(p.get("text", "") for p in parts), int(u.get("promptTokenCount", 0)),
                      int(u.get("candidatesTokenCount", 0)), raw_model=d.get("modelVersion", ""))


def _ollama_build(model, key, req, env):
    base = env.get("AXAR_BUILD_OLLAMA_URL", "")
    host = urlparse(base).hostname
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ModelRefused("ollama_not_local", "Ollama must run on this machine (127.0.0.1 / localhost)")
    msgs = ([{"role": "system", "content": req.system}] if req.system else []) + [
        {"role": "user", "content": req.prompt}]
    return (base.rstrip("/") + "/api/chat", {},
            {"model": model, "messages": msgs, "stream": False, "options": {"num_predict": req.max_output_tokens}})


def _ollama_parse(d):
    return ModelReply(d.get("message", {}).get("content", ""), int(d.get("prompt_eval_count", 0)),
                      int(d.get("eval_count", 0)), raw_model=d.get("model", ""))


PROVIDERS: dict[str, Provider] = {p.name: p for p in (
    Provider("ollama", False, "AXAR_BUILD_OLLAMA_URL", "low-risk classification (local)", _ollama_build, _ollama_parse),
    Provider("claude", True, "AXAR_BUILD_ANTHROPIC_KEY", "implementation", _anthropic_build, _anthropic_parse),
    Provider("gemini", True, "AXAR_BUILD_GEMINI_KEY", "independent long-context architecture / UI review",
             _gemini_build, _gemini_parse),
    Provider("openai", True, "AXAR_BUILD_OPENAI_KEY", "independent review (benchmark first)",
             _openai_build, _openai_parse),
)}
MOCK = "mock-local"

# Candidates per purpose, in order. Placeholder order until benchmarked on our own tasks (issue #60):
# routing follows demonstrated capability, so this table is data, not a claim about any vendor.
ROUTES = {
    "classify": ["ollama", MOCK],
    "implement": ["claude"],
    "review": ["gemini", "openai", "claude"],
    "architecture_review": ["gemini", "claude"],
}


def price(env: Mapping, p: Provider) -> tuple[int, int] | None:
    """Owner-set price in cents per million tokens: AXAR_BUILD_PRICE_CLAUDE="in,out"."""
    raw = env.get(p.price_env, "")
    m = re.fullmatch(r"\s*(\d+)\s*,\s*(\d+)\s*", raw)
    return (int(m.group(1)), int(m.group(2))) if m else None


def cost_cents(pr: tuple[int, int], tokens_in: int, tokens_out: int) -> int:
    return math.ceil((tokens_in * pr[0] + tokens_out * pr[1]) / 1_000_000)


def estimate_input_tokens(req: ModelRequest) -> int:
    # Deliberately pessimistic: ~3 characters per token, plus framing.
    return math.ceil((len(req.prompt) + len(req.system)) / 3) + 50


def state_of(name: str, env: Mapping, budget_cents: int, stopped: bool, transport_ready: bool) -> tuple[str, str]:
    if stopped:
        return "stopped", "kill switch is on"
    if name == MOCK:
        return "ready", "built in, no network, no cost"
    p = PROVIDERS[name]
    if not env.get(p.key_env or ""):
        return "not_configured", f"no credential ({p.key_env} not set)"
    if not env.get(p.model_env):
        return "not_configured", f"no model id ({p.model_env} not set)"
    if p.paid and price(env, p) is None:
        return "no_price", f"no price ({p.price_env}=\"in,out\" cents per million tokens)"
    if p.paid and budget_cents <= 0:
        return "disabled", "budget is 0; owner approval required"
    if not transport_ready:
        return "transport_disabled", "configured, but this build makes no external calls"
    return ("ready_needs_task_approval" if p.paid else "ready"), (
        "each task needs the owner's paid_model approval" if p.paid else "local model")


def connection_states(budget_cents: int, stopped: bool, env: Mapping = os.environ,
                      transport_ready: bool = False) -> list[dict]:
    out = [{"name": MOCK, "provider": "local", "paid": False,
            "role": "deterministic classification and handoff (zero cost)"}]
    out += [{"name": p.name, "provider": p.name, "paid": p.paid, "role": p.role} for p in PROVIDERS.values()]
    for row in out:
        row["state"], row["reason"] = state_of(row["name"], env, budget_cents, stopped, transport_ready)
    return out


def route(s: Session, env: Mapping, purpose: str, task_key: str | None, transport_ready: bool) -> dict:
    """Picks the first READY candidate. A review never goes to the model that implemented the task."""
    if purpose not in ROUTES:
        raise ModelRefused("bad_purpose", f"purpose must be one of {', '.join(PURPOSES)}")
    c = s.get(Control, 1)
    implementer = set()
    if task_key and purpose in ("review", "architecture_review"):
        implementer = set(s.scalars(select(ModelCall.model).where(
            ModelCall.task_key == task_key, ModelCall.purpose == "implement", ModelCall.status == "ok")))
    tried = []
    for name in ROUTES[purpose]:
        if name in implementer:
            tried.append({"model": name, "state": "excluded", "reason": "implemented this task (independence)"})
            continue
        st, why = state_of(name, env, c.budget_cents, c.stopped, transport_ready)
        tried.append({"model": name, "state": st, "reason": why})
        if st in ("ready", "ready_needs_task_approval"):
            return {"purpose": purpose, "model": name, "tried": tried}
    return {"purpose": purpose, "model": None, "tried": tried,
            "reason": "no ready model for this purpose; owner action needed (keys, price, budget)"}


# ------------------------------------------------------------------- gateway


def _mock_reply(req: ModelRequest) -> ModelReply:
    from .adapters import mock_handoff
    text = json.dumps(mock_handoff(req.prompt), ensure_ascii=False)
    return ModelReply(text, estimate_input_tokens(req), math.ceil(len(text) / 3), simulated=True, raw_model=MOCK)


def _paid_model_approved(s: Session, task_key: str | None) -> bool:
    if not task_key:
        return False
    t = s.scalar(select(Task).where(Task.key == task_key))
    if t is None:
        return False
    last = s.scalar(select(Approval).where(Approval.task_id == t.id, Approval.gate == "paid_model")
                    .order_by(Approval.id.desc()))
    return last is not None and last.decision == "approved"


def _lock_control(s: Session) -> Control:
    return s.scalar(select(Control).where(Control.id == 1).with_for_update())


def _reserve(s: Session, cents: int) -> bool:
    """Reserve ``cents`` if the budget allows it and the kill switch is off. Atomic on every database."""
    res = s.execute(update(Control)
                    .where(Control.id == 1, Control.stopped.is_(False),
                           Control.spent_cents + cents <= Control.budget_cents)
                    .values(spent_cents=Control.spent_cents + cents)
                    .execution_options(synchronize_session=False))
    return res.rowcount == 1


class Gateway:
    def __init__(self, env: Mapping | None = None, transport: Transport | None = None):
        self.env = env if env is not None else os.environ
        self.transport = transport

    @property
    def transport_ready(self) -> bool:
        return self.transport is not None

    def call(self, s: Session, now: datetime, actor: str, model: str, req: ModelRequest,
             task_key: str | None = None) -> tuple[ModelCall, ModelReply]:
        """Commits the reservation before the network call, so a crash can never lose spend."""
        from .queue import audit
        if req.purpose not in PURPOSES:
            raise ModelRefused("bad_purpose", f"purpose must be one of {', '.join(PURPOSES)}")
        if not 1 <= req.max_output_tokens <= 32_000:
            raise ModelRefused("bad_max_tokens", "max_output_tokens must be 1..32000")
        prompt, n1 = redact(req.prompt)
        system, n2 = redact(req.system)
        req = ModelRequest(req.purpose, prompt, system, req.max_output_tokens)
        row = ModelCall(task_key=task_key, actor=actor, model=model, purpose=req.purpose, status="refused",
                        prompt_sha256=hashlib.sha256((system + "\x00" + prompt).encode()).hexdigest(),
                        redactions=n1 + n2, at=now, simulated=model == MOCK)

        def refuse(code: str, why: str):
            row.reason = f"{code}: {why}"
            s.add(row)
            audit(s, now, actor, "model.refused", task_key, model=model, code=code, reason=why)
            s.commit()
            raise ModelRefused(code, why, row.id)

        c = _lock_control(s)
        if model != MOCK and model not in PROVIDERS:
            refuse("unknown_model", f"unknown model {model}")
        st, why = state_of(model, self.env, c.budget_cents, c.stopped, self.transport_ready)
        if st not in ("ready", "ready_needs_task_approval"):
            refuse(st, why)
        if model == MOCK:
            reply = _mock_reply(req)
            row.status, row.input_tokens, row.output_tokens, row.finished_at = (
                "ok", reply.input_tokens, reply.output_tokens, now)
            s.add(row)
            audit(s, now, actor, "model.call", task_key, model=model, purpose=req.purpose, cost_cents=0,
                  simulated=True)
            s.commit()
            return row, reply

        p = PROVIDERS[model]
        pr = price(self.env, p) or (0, 0)
        if p.paid and not _paid_model_approved(s, task_key):
            refuse("needs_paid_model_approval", "the owner has not approved a paid model for this task")
        reserve = cost_cents(pr, estimate_input_tokens(req), req.max_output_tokens) if p.paid else 0
        try:
            url, headers, body = p.build(self.env[p.model_env], self.env.get(p.key_env or ""), req, self.env)
        except ModelRefused as e:
            refuse(e.code, str(e))
        # One atomic statement: the budget check and the reservation cannot be split by another worker,
        # whatever the database does with FOR UPDATE (SQLite ignores it). The kill switch is re-checked here.
        if reserve and not _reserve(s, reserve):         # free local models never touch the budget
            c = s.get(Control, 1, populate_existing=True)
            if c.stopped:
                refuse("stopped", c.stop_reason or "kill switch is on")
            refuse("budget_exceeded", f"needs up to {reserve} cents; {c.budget_cents - c.spent_cents} left")
        row.status, row.reserved_cents, row.cost_cents = "reserved", reserve, reserve
        s.add(row)
        audit(s, now, actor, "model.reserved", task_key, model=model, purpose=req.purpose, reserved_cents=reserve)
        s.commit()                                           # reservation is durable before any byte is sent

        try:
            status, data = self.transport("POST", url, headers, body)
            if status != 200:
                raise RuntimeError(f"HTTP {status}")
            reply = p.parse(data)
        except Exception as e:                               # noqa: BLE001 - recorded, reservation kept
            row.status, row.reason, row.finished_at = "failed", redact(str(e))[0][:300], now
            audit(s, now, actor, "model.failed", task_key, model=model, charged_cents=reserve)
            s.commit()
            raise ModelRefused("call_failed", f"{model} call failed; reservation of {reserve} cents kept",
                               row.id) from None
        actual = cost_cents(pr, reply.input_tokens, reply.output_tokens) if p.paid else 0
        s.execute(update(Control).where(Control.id == 1)
                  .values(spent_cents=Control.spent_cents + (actual - reserve))
                  .execution_options(synchronize_session=False))
        reply.text = redact(reply.text)[0]
        row.status, row.cost_cents, row.finished_at = "ok", actual, now
        row.input_tokens, row.output_tokens, row.simulated = reply.input_tokens, reply.output_tokens, False
        audit(s, now, actor, "model.call", task_key, model=model, purpose=req.purpose, cost_cents=actual,
              reserved_cents=reserve, over_estimate=actual > reserve)
        s.commit()
        return row, reply


def call_out(r: ModelCall) -> dict:
    return {"id": r.id, "model": r.model, "purpose": r.purpose, "status": r.status, "reason": r.reason,
            "cost_cents": r.cost_cents, "reserved_cents": r.reserved_cents, "input_tokens": r.input_tokens,
            "output_tokens": r.output_tokens, "simulated": r.simulated, "redactions": r.redactions,
            "prompt_sha256": r.prompt_sha256}
