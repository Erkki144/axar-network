"""AI proposals (ADR-0007, CORE protocol P0 — issue #60).

An AI agent never writes a ledger, a price or anything else directly. It can
only file a *proposal*: an allowlisted intent plus a strictly validated
payload. A person with the intent's own permission reviews it and approves the
exact payload hash they saw; the server then runs the ordinary domain command
in the same transaction, with that person as the actor. Nothing here bypasses
the domain rules: a price the AI proposes still becomes a price DRAFT that a
second person must publish (four eyes, catalog.approve_price).

Invariants (tests/test_ai_proposals.py):
- unknown intents and every till / money intent (action_contract.ACTIONS:
  sales, payments, refunds, drawer cash) are refused at submission;
- payload keys and types are checked; extra keys (e.g. ``tenant_id``) refuse;
- the same agent + idempotency key returns the first proposal; a different
  payload under that key is a conflict;
- approval must carry the payload hash shown to the approver (stale UI = 409);
- a proposal expires; the state the AI looked at is fingerprinted and an
  approval after that state moved is refused as stale;
- a proposal executes at most once (row lock + status check);
- every query is tenant-scoped (plus PostgreSQL RLS);
- an AI identity can never approve, and the agent name can never be a person.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import action_contract, auth, catalog
from .models import AiProposal, PriceList, PriceVersion, Product
from .services import Conflict, DomainError, Forbidden, IdempotencyConflict, NotFound

DEFAULT_TTL = timedelta(hours=24)
MAX_TTL = timedelta(days=7)
AGENT_PREFIX = "ai:"


class InvalidProposal(DomainError):
    status_code = 422
    code = "invalid_proposal"


class IntentNotAllowed(Forbidden):
    code = "intent_not_allowed_for_ai"


class StaleProposal(Conflict):
    code = "stale_proposal"


class ProposalExpired(Conflict):
    code = "proposal_expired"


def _canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


# ------------------------------------------------------------------ intents


@dataclass(frozen=True)
class AiIntent:
    """What an AI may propose. ``fields`` = name -> (type, required)."""
    name: str
    permission: str                 # the approver needs this (same as the manual screen)
    tenant_wide: bool               # catalog/prices: owner or tenant-wide manager only
    fields: dict[str, tuple[type, bool]]
    observe: Callable[[Session, str, dict, datetime], dict]      # state the proposal depends on
    execute: Callable[[Session, str, dict, str, datetime, str], str]  # -> result id


def _price_target(s: Session, tenant_id: str, p: dict) -> None:
    if s.scalar(select(Product.id).where(Product.tenant_id == tenant_id, Product.id == p["product_id"])) is None:
        raise NotFound(f"product {p['product_id']} not found")
    if p.get("price_list_id") is not None and s.scalar(select(PriceList.id).where(
            PriceList.tenant_id == tenant_id, PriceList.id == p["price_list_id"])) is None:
        raise NotFound(f"price list {p['price_list_id']} not found")


def _observe_price(s: Session, tenant_id: str, p: dict, now: datetime) -> dict:
    _price_target(s, tenant_id, p)
    latest = catalog._latest_approved(s, tenant_id, p["product_id"], p.get("price_list_id"), now)
    pending = s.scalars(select(PriceVersion.id).where(
        PriceVersion.tenant_id == tenant_id, PriceVersion.product_id == p["product_id"],
        PriceVersion.status == "draft").order_by(PriceVersion.id)).all()
    return {"approved_version": latest.id if latest else None, "drafts": list(pending)}


def _execute_price(s: Session, tenant_id: str, p: dict, actor: str, now: datetime, proposal_id: str) -> str:
    reason = f"AI ettepanek {proposal_id[:8]}" + (f": {p['reason']}" if p.get("reason") else "")
    v = catalog.propose_price(s, tenant_id, actor=actor, now=now, product_id=p["product_id"],
                              price_list_id=p.get("price_list_id"), price_cents=p.get("price_cents"),
                              reason=reason[:200])
    return v.id


AI_INTENTS: dict[str, AiIntent] = {
    # Result is a price DRAFT created by the approving person; publishing it
    # still needs a second person with pricing.approve (four eyes).
    "price.propose": AiIntent(
        "price.propose", "catalog.write", True,
        {"product_id": (int, True), "price_list_id": (int, False), "price_cents": (int, False),
         "reason": (str, False)},
        _observe_price, _execute_price),
}

# Money, stock and till actions are never open to AI, whatever the registry says.
_NEVER = frozenset(action_contract.ACTIONS)


def _validate(intent: str, payload) -> tuple[AiIntent, dict]:
    if intent in _NEVER:
        raise IntentNotAllowed(f"AI may not propose till or money actions ({intent})")
    spec = AI_INTENTS.get(intent)
    if spec is None:
        raise IntentNotAllowed(f"unknown intent: {intent}")
    if not isinstance(payload, dict):
        raise InvalidProposal("payload must be an object")
    extra = set(payload) - set(spec.fields)
    if extra:
        raise InvalidProposal(f"unexpected fields: {sorted(extra)}")
    clean = {}
    for name, (typ, required) in spec.fields.items():
        if name not in payload or payload[name] is None:
            if required:
                raise InvalidProposal(f"missing field: {name}")
            continue
        value = payload[name]
        if type(value) is not typ:              # bool is not int; "5" is not 5
            raise InvalidProposal(f"{name} must be {typ.__name__}")
        if typ is str and len(value) > 200:
            raise InvalidProposal(f"{name} is too long")
        if typ is int and value < 0:
            raise InvalidProposal(f"{name} must not be negative")
        clean[name] = value
    return spec, clean


# ------------------------------------------------------------------ lifecycle


def out(p: AiProposal) -> dict:
    return {"id": p.id, "intent": p.intent, "payload": json.loads(p.payload), "payload_hash": p.payload_hash,
            "agent": p.agent, "rationale": p.rationale, "source_ref": p.source_ref, "status": p.status,
            "created_at": p.created_at.isoformat(), "expires_at": p.expires_at.isoformat(),
            "decided_by": p.decided_by, "decided_at": p.decided_at.isoformat() if p.decided_at else None,
            "decision_note": p.decision_note, "result_ref": p.result_ref}


def submit(s: Session, tenant_id: str, *, agent: str, intent: str, payload: dict, idempotency_key: str,
           now: datetime, rationale: str | None = None, source_ref: str | None = None,
           ttl: timedelta = DEFAULT_TTL) -> tuple[AiProposal, bool]:
    """File a proposal. Returns (proposal, created). Executes nothing."""
    if not agent.startswith(AGENT_PREFIX) or not 4 <= len(agent) <= 64:
        raise InvalidProposal("agent must be named 'ai:<name>'")
    if not 8 <= len(idempotency_key) <= 80:
        raise InvalidProposal("idempotency key must be 8-80 characters")
    if not timedelta(minutes=1) <= ttl <= MAX_TTL:
        raise InvalidProposal("ttl must be between 1 minute and 7 days")
    spec, clean = _validate(intent, payload)
    body = _canonical({"intent": intent, "payload": clean})
    digest = _sha(body)
    existing = s.scalar(select(AiProposal).where(
        AiProposal.tenant_id == tenant_id, AiProposal.agent == agent,
        AiProposal.idempotency_key == idempotency_key))
    if existing is not None:
        if existing.payload_hash != digest:
            raise IdempotencyConflict("this idempotency key was used for another proposal")
        return existing, False
    observed = spec.observe(s, tenant_id, clean, now)
    p = AiProposal(id=str(uuid.uuid4()), tenant_id=tenant_id, intent=intent, payload=_canonical(clean),
                   payload_hash=digest, observed_hash=_sha(_canonical(observed)), agent=agent,
                   idempotency_key=idempotency_key, rationale=(rationale or None) and rationale[:500],
                   source_ref=(source_ref or None) and source_ref[:100], status="pending",
                   created_at=now, expires_at=now + ttl)
    s.add(p)
    s.flush()
    return p, True


def _locked(s: Session, tenant_id: str, proposal_id: str) -> AiProposal:
    p = s.scalar(select(AiProposal).where(AiProposal.tenant_id == tenant_id, AiProposal.id == proposal_id)
                 .with_for_update())
    if p is None:
        raise NotFound("proposal not found")
    return p


def _decider(who: auth.Principal, spec: AiIntent) -> None:
    if who.staff_id.startswith(AGENT_PREFIX):
        raise Forbidden("an AI identity can never decide a proposal")
    if not who.can(spec.permission):
        raise Forbidden(f"your role may not do this ({spec.permission})")
    if spec.tenant_wide and who.visible_locations() is not None:
        raise Forbidden("this proposal affects every outlet (owner or tenant-wide manager)")


def pending(s: Session, tenant_id: str, now: datetime) -> list[dict]:
    rows = s.scalars(select(AiProposal).where(AiProposal.tenant_id == tenant_id, AiProposal.status == "pending")
                     .order_by(AiProposal.created_at)).all()
    return [{**out(p), "expired": now >= p.expires_at} for p in rows]


def get(s: Session, tenant_id: str, proposal_id: str) -> AiProposal:
    p = s.scalar(select(AiProposal).where(AiProposal.tenant_id == tenant_id, AiProposal.id == proposal_id))
    if p is None:
        raise NotFound("proposal not found")
    return p


def check_fresh(s: Session, p: AiProposal, now: datetime) -> None:
    """Raise if the proposal can no longer be approved as shown."""
    if p.status != "pending":
        raise Conflict(f"this proposal was already {p.status}")
    if now >= p.expires_at:
        raise ProposalExpired("this proposal has expired; ask for a new one")
    spec = AI_INTENTS[p.intent]
    seen = _sha(_canonical(spec.observe(s, p.tenant_id, json.loads(p.payload), now)))
    if seen != p.observed_hash:
        raise StaleProposal("the data changed after the proposal was made; ask for a new one")


def approve(s: Session, who: auth.Principal, proposal_id: str, *, payload_hash: str, now: datetime,
            note: str | None = None) -> AiProposal:
    """Approve the exact payload and run the domain command once, as ``who``."""
    p = _locked(s, who.tenant_id, proposal_id)
    spec = AI_INTENTS.get(p.intent)
    if spec is None:                       # intent withdrawn from the allowlist after filing
        raise IntentNotAllowed(f"intent is no longer allowed: {p.intent}")
    _decider(who, spec)
    if payload_hash != p.payload_hash:
        raise StaleProposal("you approved a different version of this proposal; reload it")
    check_fresh(s, p, now)                 # refusal rolls back: the proposal stays pending, never half-run
    result = spec.execute(s, who.tenant_id, json.loads(p.payload), who.staff_id, now, p.id)
    p.status, p.decided_by, p.decided_at = "executed", who.staff_id, now
    p.decision_note, p.result_ref = (note or None) and note[:200], result
    s.flush()
    return p


def reject(s: Session, who: auth.Principal, proposal_id: str, *, now: datetime, note: str | None = None) -> AiProposal:
    p = _locked(s, who.tenant_id, proposal_id)
    spec = AI_INTENTS.get(p.intent)
    if spec is not None:
        _decider(who, spec)
    elif who.staff_id.startswith(AGENT_PREFIX):
        raise Forbidden("an AI identity can never decide a proposal")
    if p.status != "pending":
        raise Conflict(f"this proposal was already {p.status}")
    p.status, p.decided_by, p.decided_at = "rejected", who.staff_id, now
    p.decision_note = (note or None) and note[:200]
    s.flush()
    return p
