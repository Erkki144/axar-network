# ADR-0007 — AI is advisory and policy-gated

Status: **Accepted** (owner directive, #15).

**Decision.**
- AI may *propose* typed actions (e.g. "draft purchase order", "flag variance"). A deterministic policy validates the proposal, and a human approves anything with external or financial effect.
- AI never writes ledgers, runs SQL or shell against production, or reads across tenants.
- Text from invoices, issues or guests is data, not instructions, and passes through a prompt-injection boundary.
- No paid AI is activated without owner approval.

**Implementation (CORE P0, #60).** `products/axar-pos/axar_pos/proposals.py`: allowlisted intents only (never till or
money actions from `action_contract.ACTIONS`), strict payload, approval bound to the payload hash, expiry and a
stale-state fingerprint, execute-once, tenant-scoped with RLS (migration 0017). The approved proposal runs the
ordinary domain command as the approving person. Tests: `products/axar-pos/tests/test_ai_proposals.py`.
