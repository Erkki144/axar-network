"""Owner 07.12 ("tühistus"): an item the kitchen already has leaves an open bill only as a void.

Real POS practice: a reason, a DIFFERENT manager's PIN approval (unless the person is a
manager), and a void ticket so the kitchen stops making it. Append-only record.
Runs on SQLite and PostgreSQL (RLS).
"""

import uuid

from test_orders import open_order, send, set_lines


def void(cl, order, product_id, qty=1, reason="CUSTOMER_CHANGED", text=None, key=None, approval=None):
    h = {"Idempotency-Key": key or str(uuid.uuid4())}
    if approval:
        h["X-Approval-Id"] = approval
    body = {"version": order["version"], "product_id": product_id, "quantity": qty, "reason_code": reason}
    if text is not None:
        body["reason_text"] = text
    return cl.post(f"/api/v1/orders/{order['id']}/void", body, headers=h)


# ------------------------------------------------------------- demo identity (rules)

def sent_soup(a, n=2):
    o = set_lines(a, open_order(a), [("SAI", n)]).json()
    return send(a, o).json()["order"]


def test_void_reduces_the_bill_and_tells_the_kitchen(a):
    o = sent_soup(a, 2)
    r = void(a, o, a.product_id("SAI"), 1, "KITCHEN_ERROR")
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["order"]["lines"][0]["quantity"] == 1 and out["order"]["lines"][0]["sent_quantity"] == 1
    t = out["ticket"]
    assert t["void"] is True and t["lines"][0]["quantity"] == 1
    assert t["lines"][0]["note"].startswith("TÜHISTA")
    kds = a.get("/api/v1/kitchen/tickets").json()
    assert any(x["id"] == t["id"] and x["void"] for x in kds)


def test_voiding_everything_removes_the_line(a):
    o = sent_soup(a, 1)
    r = void(a, o, a.product_id("SAI"), 1)
    assert r.status_code == 201 and r.json()["order"]["lines"] == []


def test_a_retry_with_the_same_key_voids_once(a):
    o = sent_soup(a, 2)
    first = void(a, o, a.product_id("SAI"), 1, key="void-key-0001")
    again = void(a, o, a.product_id("SAI"), 1, key="void-key-0001")
    assert first.status_code == 201 and again.status_code == 200
    assert again.json()["void"]["id"] == first.json()["void"]["id"]
    assert a.get(f"/api/v1/orders/{o['id']}").json()["lines"][0]["quantity"] == 1


def test_void_rules(a):
    o = sent_soup(a, 1)
    pid = a.product_id("SAI")
    assert void(a, o, pid, 2).status_code == 422                              # more than was sent
    assert void(a, o, pid, 1, "OTHER").status_code == 422                     # "other" needs a reason
    assert void(a, o, pid, 1, "OTHER", text="  ").status_code == 422
    assert void(a, o, pid, 1, "LOST").status_code == 422                      # unknown code
    o2 = set_lines(a, o, [("SAI", 1), ("KOHV", 1)]).json()                    # KOHV not sent yet
    assert void(a, o2, a.product_id("KOHV"), 1).status_code == 422            # remove it instead
    stale = void(a, o, pid, 1)                                                # old version
    assert stale.status_code == 409 and stale.json()["error"] == "order_changed"
    assert void(a, o2, pid, 1, "OTHER", text="külaline lahkus").status_code == 201


def test_a_paid_bill_cannot_be_voided(a):
    a.open_drawer()
    o = sent_soup(a, 1)
    from test_orders import pay
    assert pay(a, o, 500).status_code == 201
    o = a.get(f"/api/v1/orders/{o['id']}").json()
    r = void(a, o, a.product_id("SAI"), 1)
    assert r.status_code in (404, 409, 422), r.text


def test_another_tenant_cannot_void(a, b):
    o = sent_soup(a, 1)
    r = void(b, o, a.product_id("SAI"), 1)
    assert r.status_code == 404


def test_reconciliation_counts_a_void_ticket_as_taken_back(a, app):
    from axar_pos import reconcile
    from axar_pos.models import OrderVoid
    from sqlalchemy import delete

    o = sent_soup(a, 3)
    o = void(a, o, a.product_id("SAI"), 1).json()["order"]           # partial
    full = set_lines(a, open_order(a, "A2"), [("KOHV", 1)]).json()
    full = send(a, full).json()["order"]
    void(a, full, a.product_id("KOHV"), 1)                           # whole line gone

    def r11():
        with app.state.session_factory() as s:
            return next(c for c in reconcile.check(s, "t-a")["checks"] if c["check"] == "R11.orders_kitchen")
    assert r11()["status"] == "ok", r11()
    with app.state.session_factory() as s:                           # a void ticket nobody can explain
        s.execute(delete(OrderVoid).where(OrderVoid.order_id == full["id"]))
        s.commit()
    bad = r11()
    assert bad["status"] == "fail" and "void ticket without a void record" in str(bad)


def test_a_partly_paid_bill_is_frozen_for_voids_too(a):
    from test_payments import pay as pay_part
    a.open_drawer()
    o = sent_soup(a, 2)
    assert pay_part(a, o["id"], "card", 100, 398).status_code == 201         # 2 × 1,99
    o = a.get(f"/api/v1/orders/{o['id']}").json()
    r = void(a, o, a.product_id("SAI"), 1)
    assert r.status_code == 409 and r.json()["error"] == "order_not_open", r.text
