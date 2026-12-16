"""#48 slice 2 with real server auth: the step-up approval of a card refund.

A lost terminal answer is retried with the same Idempotency-Key WITHOUT a second
manager PIN (the approval was used by this refund); a declined card refund uses
the approval up, so a new refund needs a new PIN."""

import uuid

from test_auth import approve, open_drawer, settings, shop, world  # noqa: F401  (fixtures)


def _till_card_sale(shop):
    till = shop["till"]
    open_drawer(till, shop["reg"], 0)
    table = next(t["id"] for t in till.get("/api/v1/tables").json() if t["code"] == "TL1")
    o = till.post(f"/api/v1/tables/{table}/order").json()
    kohv = next(p["id"] for p in till.get("/api/v1/products").json() if p["sku"] == "KOHV")
    o = till.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"],
                                                      "lines": [{"product_id": kohv, "quantity": 2}]}).json()
    r = till.post(f"/api/v1/orders/{o['id']}/payments", {"method": "card", "register_id": shop["reg"],
                  "expected_total_cents": 500, "amount_cents": 500}, {"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text
    return r.json()["bill"]["sale_id"]


def test_step_up_approval_covers_the_retry_of_a_lost_answer_and_a_decline_uses_it_up(shop):
    till = shop["till"]
    sale_id = _till_card_sale(shop)
    body = {"register_id": shop["reg"], "lines": [{"line_no": 1, "quantity": 1}], "reason": "klient tagastas"}
    path = f"/api/v1/sales/{sale_id}/refunds"
    ap = approve(shop, sale_id, body).json()["approval_id"]
    lost = till.post(path, {**body, "simulate": "timeout"}, {"Idempotency-Key": "card-step-up-1", "X-Approval-Id": ap})
    assert lost.status_code == 409 and lost.json()["error"] == "card_refund_unknown"
    # Same key: no second PIN needed (the approval was used by THIS refund) ...
    ok = till.post(path, body, {"Idempotency-Key": "card-step-up-1"})
    assert ok.status_code == 201, ok.text
    assert (ok.json()["approved_by"], ok.json()["approver_role"], ok.json()["payment_method"]) \
        == (shop["manager"], "manager", "card")
    # ... and that approval cannot authorise another refund.
    again = till.post(path, body, {"Idempotency-Key": str(uuid.uuid4()), "X-Approval-Id": ap})
    assert again.status_code == 403
    ap2 = approve(shop, sale_id, body).json()["approval_id"]
    declined = till.post(path, {**body, "simulate": "declined"}, {"Idempotency-Key": "card-step-up-2",
                                                                  "X-Approval-Id": ap2})
    assert declined.status_code == 422 and declined.json()["error"] == "card_refund_declined"
    reuse = till.post(path, body, {"Idempotency-Key": str(uuid.uuid4()), "X-Approval-Id": ap2})
    assert reuse.status_code == 403                                   # a new refund needs a new PIN
