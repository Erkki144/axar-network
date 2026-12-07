"""CORE protocol P0 (issue #60): AI proposals run only through authorized domain commands.

ADR-0007: AI may propose typed actions; a deterministic policy validates them and a person approves.
These tests are the acceptance list from the owner's #60 comment that applies here: duplicate
submission, stale approval (hash, expiry and moved state), execute-once, cross-tenant access,
irreversible / money actions, and "no direct DB writes by AI" (nothing changes until a person approves).
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from axar_pos import action_contract, auth, proposals
from axar_pos.db import bind_tenant
from axar_pos.models import AiProposal, PriceVersion
from sqlalchemy import func, select

MARI, JAAN = "mari", "jaan"


def submit(app, clock, tenant="t-a", key="key-00000001", intent="price.propose", payload=None, **kw):
    with app.state.session_factory.begin() as s:
        bind_tenant(s, tenant)
        p, created = proposals.submit(s, tenant, agent=kw.pop("agent", "ai:hinnaabi"), intent=intent,
                                      payload=payload, idempotency_key=key, now=clock(),
                                      rationale=kw.pop("rationale", "kohvi omahind tõusis"), **kw)
        return proposals.out(p), created


def counts(app, tenant="t-a"):
    with app.state.session_factory() as s:
        bind_tenant(s, tenant)
        return (s.scalar(select(func.count(AiProposal.id)).where(AiProposal.tenant_id == tenant)),
                s.scalar(select(func.count(PriceVersion.id)).where(PriceVersion.tenant_id == tenant)))


def mgr(a, who):
    return a.as_role("manager", cashier=who)


def price_of(a, sku):
    return next(p["price_cents"] for p in a.get(f"/api/v1/products?register_id={a.register_id()}").json()
                if p["sku"] == sku)


def approve(a, p, who=MARI, payload_hash=None):
    return mgr(a, who).post(f"/api/v1/ai/proposals/{p['id']}/approve",
                            {"payload_hash": payload_hash or p["payload_hash"]})


@pytest.fixture
def kohv(a):
    return a.product_id("KOHV")


# ------------------------------------------------------------------ happy path


def test_ai_proposal_changes_nothing_until_a_person_approves_and_then_still_needs_four_eyes(a, app, clock, kohv):
    p, created = submit(app, clock, payload={"product_id": kohv, "price_cents": 280})
    assert created and p["status"] == "pending" and p["agent"] == "ai:hinnaabi"
    assert counts(app) == (1, 0) and price_of(a, "KOHV") == 250          # AI wrote no price, no draft
    listed = mgr(a, MARI).get("/api/v1/ai/proposals").json()
    assert [x["id"] for x in listed] == [p["id"]] and listed[0]["rationale"] == "kohvi omahind tõusis"
    detail = mgr(a, MARI).get(f"/api/v1/ai/proposals/{p['id']}").json()
    assert detail["approvable"] is True and detail["blocked_by"] is None

    r = approve(a, p, MARI)
    assert r.status_code == 200, r.text
    done = r.json()
    assert done["status"] == "executed" and done["decided_by"] == MARI and done["result_ref"]
    drafts = mgr(a, JAAN).get("/api/v1/pricing/prices/pending").json()
    assert [(d["id"], d["created_by"], d["price_cents"]) for d in drafts] == [(done["result_ref"], MARI, 280)]
    assert "AI ettepanek" in drafts[0]["reason"]
    assert price_of(a, "KOHV") == 250                                     # a draft is not a price

    # the person who approved the AI proposal is the proposer of the draft: four eyes still applies
    assert mgr(a, MARI).post(f"/api/v1/pricing/prices/{done['result_ref']}/approve", {}).status_code == 403
    assert mgr(a, JAAN).post(f"/api/v1/pricing/prices/{done['result_ref']}/approve", {}).status_code == 200
    assert price_of(a, "KOHV") == 280


# ------------------------------------------------------------------ what AI may never propose


@pytest.mark.parametrize("intent", sorted(action_contract.ACTIONS))
def test_till_and_money_actions_are_never_open_to_ai(app, clock, intent):
    with pytest.raises(proposals.IntentNotAllowed):
        submit(app, clock, intent=intent, payload={})
    assert counts(app) == (0, 0)


@pytest.mark.parametrize("intent", ["sql.execute", "ledger.write", "price.publish", ""])
def test_unknown_intents_are_refused(app, clock, intent):
    with pytest.raises(proposals.IntentNotAllowed):
        submit(app, clock, intent=intent, payload={"product_id": 1})
    assert counts(app) == (0, 0)


@pytest.mark.parametrize("payload,why", [
    ({"product_id": 1, "price_cents": 280, "tenant_id": "t-b"}, "unexpected fields"),
    ({"product_id": 1, "price_cents": 280, "sql": "DELETE FROM sales"}, "unexpected fields"),
    ({"product_id": "1", "price_cents": 280}, "must be int"),
    ({"product_id": True, "price_cents": 280}, "must be int"),
    ({"price_cents": 280}, "missing field"),
    ({"product_id": 1, "price_cents": -5}, "negative"),
    ({"product_id": 1, "price_cents": 280, "reason": "x" * 201}, "too long"),
    ([1, 2], "must be an object"),
])
def test_payload_is_strictly_typed(app, clock, payload, why):
    with pytest.raises(proposals.InvalidProposal, match=why):
        submit(app, clock, payload=payload)
    assert counts(app) == (0, 0)


def test_agent_must_be_an_ai_identity_and_ttl_is_bounded(app, clock, kohv):
    for agent in ("mari", "", "ai:" + "x" * 70):
        with pytest.raises(proposals.InvalidProposal):
            submit(app, clock, payload={"product_id": kohv, "price_cents": 1}, agent=agent)
    with pytest.raises(proposals.InvalidProposal):
        submit(app, clock, payload={"product_id": kohv, "price_cents": 1}, ttl=timedelta(days=30))


# ------------------------------------------------------------------ duplicates, staleness, execute once


def test_duplicate_submission_returns_the_first_and_a_changed_payload_conflicts(app, clock, kohv):
    first, created = submit(app, clock, payload={"product_id": kohv, "price_cents": 280})
    again, created2 = submit(app, clock, payload={"product_id": kohv, "price_cents": 280})
    assert created and not created2 and again["id"] == first["id"]
    with pytest.raises(proposals.IdempotencyConflict):
        submit(app, clock, payload={"product_id": kohv, "price_cents": 999})
    assert counts(app) == (1, 0)


def test_approval_must_carry_the_hash_the_approver_saw(a, app, clock, kohv):
    p, _ = submit(app, clock, payload={"product_id": kohv, "price_cents": 280})
    r = approve(a, p, payload_hash="0" * 64)
    assert r.status_code == 409 and r.json()["error"] == "stale_proposal"
    assert counts(app) == (1, 0)
    assert mgr(a, MARI).get(f"/api/v1/ai/proposals/{p['id']}").json()["status"] == "pending"


def test_expired_proposal_cannot_be_approved(a, app, clock, kohv):
    p, _ = submit(app, clock, payload={"product_id": kohv, "price_cents": 280}, ttl=timedelta(hours=1))
    clock.at += timedelta(hours=1)
    detail = mgr(a, MARI).get(f"/api/v1/ai/proposals/{p['id']}").json()
    assert detail["approvable"] is False and detail["blocked_by"] == "proposal_expired"
    r = approve(a, p)
    assert r.status_code == 409 and r.json()["error"] == "proposal_expired"
    assert counts(app) == (1, 0)


def test_approval_is_refused_when_the_data_moved_after_the_ai_looked(a, app, clock, kohv):
    p, _ = submit(app, clock, payload={"product_id": kohv, "price_cents": 280})
    # meanwhile a person publishes another coffee price through the normal screen
    d = mgr(a, JAAN).post("/api/v1/pricing/prices", {"product_id": kohv, "price_cents": 260}).json()
    assert mgr(a, MARI).post(f"/api/v1/pricing/prices/{d['id']}/approve", {}).status_code == 200
    detail = mgr(a, MARI).get(f"/api/v1/ai/proposals/{p['id']}").json()
    assert detail["approvable"] is False and detail["blocked_by"] == "stale_proposal"
    r = approve(a, p)
    assert r.status_code == 409 and r.json()["error"] == "stale_proposal"
    assert price_of(a, "KOHV") == 260


def test_a_competing_draft_also_makes_the_proposal_stale(a, app, clock, kohv):
    p, _ = submit(app, clock, payload={"product_id": kohv, "price_cents": 280})
    assert mgr(a, JAAN).post("/api/v1/pricing/prices", {"product_id": kohv, "price_cents": 270}).status_code == 201
    assert approve(a, p).json()["error"] == "stale_proposal"


def test_a_proposal_executes_at_most_once(a, app, clock, kohv):
    p, _ = submit(app, clock, payload={"product_id": kohv, "price_cents": 280})
    assert approve(a, p, MARI).status_code == 200
    r = approve(a, p, JAAN)
    assert r.status_code == 409 and "already executed" in r.json()["message"]
    assert mgr(a, JAAN).post(f"/api/v1/ai/proposals/{p['id']}/reject", {}).status_code == 409
    assert counts(app) == (1, 1)


def test_rejected_proposal_never_runs(a, app, clock, kohv):
    p, _ = submit(app, clock, payload={"product_id": kohv, "price_cents": 280})
    r = mgr(a, JAAN).post(f"/api/v1/ai/proposals/{p['id']}/reject", {"note": "liiga kallis"})
    assert r.status_code == 200 and r.json()["status"] == "rejected" and r.json()["decision_note"] == "liiga kallis"
    assert approve(a, p).status_code == 409
    assert counts(app) == (1, 0) and mgr(a, MARI).get("/api/v1/ai/proposals").json() == []


def test_domain_rules_still_apply_and_a_refused_command_leaves_the_proposal_pending(a, app, clock, kohv):
    p, _ = submit(app, clock, payload={"product_id": kohv, "price_cents": 10_000_001})   # above the typo guard
    r = approve(a, p)
    assert r.status_code == 422 and "100 000" in r.json()["message"]
    assert counts(app) == (1, 0)
    assert mgr(a, MARI).get(f"/api/v1/ai/proposals/{p['id']}").json()["status"] == "pending"


# ------------------------------------------------------------------ tenants and identities


def test_other_tenant_cannot_see_approve_or_target(a, b, app, clock, kohv):
    p, _ = submit(app, clock, payload={"product_id": kohv, "price_cents": 280})
    assert mgr(b, MARI).get("/api/v1/ai/proposals").json() == []
    assert mgr(b, MARI).get(f"/api/v1/ai/proposals/{p['id']}").status_code == 404
    assert approve(b, p).status_code == 404
    assert mgr(b, MARI).post(f"/api/v1/ai/proposals/{p['id']}/reject", {}).status_code == 404
    with pytest.raises(proposals.NotFound):                       # t-b agent naming a t-a product
        submit(app, clock, tenant="t-b", payload={"product_id": kohv, "price_cents": 1})
    assert counts(app) == (1, 0) and counts(app, "t-b") == (0, 0)


def test_an_ai_identity_can_never_decide(a, app, clock, kohv):
    p, _ = submit(app, clock, payload={"product_id": kohv, "price_cents": 280})
    r = approve(a, p, "ai:hinnaabi")
    assert r.status_code == 403 and "AI identity" in r.json()["message"]
    assert mgr(a, "ai:hinnaabi").post(f"/api/v1/ai/proposals/{p['id']}/reject", {}).status_code == 403
    assert counts(app) == (1, 0)


def _principal(roles, location_ids=frozenset({None}), staff="mari"):
    return auth.Principal(tenant_id="t-a", tenant_name="Kohvik A", staff_id=staff, staff_name=staff,
                          roles=frozenset(roles), kind="admin", location_ids=frozenset(location_ids))


def test_approver_needs_the_intents_own_permission_and_tenant_wide_scope(app, clock, kohv):
    p, _ = submit(app, clock, payload={"product_id": kohv, "price_cents": 280})
    cases = [(_principal({"cashier"}), "catalog.write"),
             (_principal({"manager"}, location_ids={1}), "every outlet")]
    for who, why in cases:
        with app.state.session_factory() as s:
            bind_tenant(s, "t-a")
            with pytest.raises(proposals.Forbidden, match=why):
                proposals.approve(s, who, p["id"], payload_hash=p["payload_hash"], now=clock())
    assert counts(app) == (1, 0)


def test_ai_routes_are_office_only(a, app):
    from axar_pos import realms

    for path in ("/api/v1/ai/proposals", "/api/v1/ai/proposals/{proposal_id}/approve"):
        assert realms.realm_of("POST", path) == realms.OFFICE
    with pytest.raises(realms.WrongRealm):
        realms.check("POST", "/api/v1/ai/proposals/{proposal_id}/approve", "till", False)
