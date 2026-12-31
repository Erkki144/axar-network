"""F83: the till must know which refusals prove that no money was recorded.

A refusal it does not know counts as "result unknown" and locks the till until the same request succeeds.
For a refusal that can never happen. So every refusal of the server is sorted here, new ones too."""

import importlib
import pkgutil
import re
import uuid
from pathlib import Path

import axar_pos
from axar_pos.services import DomainError
from test_payments import bill, open_bill, pay

APP = (Path(axar_pos.__file__).parent / "static" / "one" / "app.mjs").read_text(encoding="utf-8")
FINAL = set(re.findall(r"'(\w+)'", re.search(r"DEFINITIVE_CODES = new Set\(\[(.*?)\]\)", APP, re.S)[1]))

# A payment, sale or refund may exist or be on its way: only the same key may be tried again.
UNKNOWN = {"card_refund_in_progress", "card_refund_unknown", "card_refund_unrecorded", "conflict", "dispatch_in_progress",
           "forbidden", "idempotency_key_reused"}
# Signing in again (or waiting) comes first; the payment waits for it with its key.
SIGN_IN = {"device_required", "device_revoked", "invalid_credentials", "locked", "mfa_required", "pin_not_known_here",
           "pin_only_mode", "unauthorized"}
# Never the answer to a sale, a bill payment or a refund.
ELSEWHERE = {
    # Office AI planning only; never a sale, payment or refund outcome.
    "ai_daily_budget_exhausted", "already_posted", "bank_line_changed", "count_not_draft", "count_order", "counted_since", "course_locked", "day_closed", "day_not_ready",
    "discounts_changed",
    "drawer_already_open", "duplicate_document", "edge_setup_refused", "intent_not_allowed_for_ai", "lines_conflict",
    "node_needs_register", "node_other_register", "not_a_draft", "note_has_invoice", "note_locked", "nothing_to_send",
    "order_not_open", "pending_stock_events", "pin_unavailable", "price_mismatch", "proposal_expired", "setup_closed",
    "setup_code_invalid", "shift_final", "shift_has_till", "stale_proposal", "table_busy", "table_occupied",
    "table_sale", "ticket_done", "ticket_not_ready", "ticket_served", "domain_error"}


def refusals():
    """Every refusal the server has, except 422 (always final for the till) and 5xx (always unknown)."""
    for m in pkgutil.iter_modules(axar_pos.__path__):
        if m.name not in ("main", "worker", "cli"):
            importlib.import_module(f"axar_pos.{m.name}")
    todo, codes = [DomainError], set()
    while todo:
        c = todo.pop()
        todo += c.__subclasses__()
        if c.__module__.startswith("axar_pos.") and 400 <= c.status_code < 500 and c.status_code != 422:
            codes.add(c.code)
    return codes


def test_every_refusal_is_sorted():
    codes = refusals()
    groups = [FINAL, UNKNOWN, SIGN_IN, ELSEWHERE]
    assert len(codes) > 50 and "bill_changed" in codes
    unsorted = codes - set().union(*groups)
    assert not unsorted, f"decide for {unsorted}: does it prove that nothing was recorded (DEFINITIVE_CODES in app.mjs)?"
    assert sum(map(len, groups)) == len(set().union(*groups)), "a refusal is in two groups"
    assert UNKNOWN | SIGN_IN | ELSEWHERE <= codes, "a refusal that no longer exists"


def test_a_final_refusal_leaves_no_payment_with_that_key(a):
    a.open_drawer()
    o = open_bill(a, [("KOHV", 2)])
    changed, closed = str(uuid.uuid4()), str(uuid.uuid4())

    def recorded(key):
        return a.get(f"/api/v1/operations/{key}").json()["status"]

    r = pay(a, o["id"], "cash", 400, 400, key=changed, tendered_cents=400)
    assert (r.status_code, r.json()["error"], recorded(changed)) == (409, "bill_changed", "not_recorded")
    done = str(uuid.uuid4())
    assert pay(a, o["id"], "cash", 500, 500, key=done, tendered_cents=500).status_code == 201
    r = pay(a, o["id"], "cash", 500, 500, key=closed, tendered_cents=500)
    assert (r.status_code, r.json()["error"], recorded(closed)) == (409, "bill_closed", "not_recorded")
    # The payment that did go through is answered as itself, never with a refusal.
    again = pay(a, o["id"], "cash", 500, 500, key=done, tendered_cents=500)
    assert again.status_code == 200 and recorded(done) == "recorded" and bill(a, o["id"])["paid_cents"] == 500
