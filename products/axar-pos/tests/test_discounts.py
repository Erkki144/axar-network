"""Owner 07.12 ("allahindlus"): % off one line of a table bill, with a reason.

The discount lives on the bill line; the quote, the bill, the sale, the receipt and
refunds all use the same server pricing (gross = unit × qty − half-up discount).
100 % puts the item on the house. R2 proves every sale line. SQLite and PostgreSQL.
"""

import pytest
from sqlalchemy import update

from axar_pos import reconcile
from axar_pos.models import SaleLine
from test_payments import bill, open_bill, pay


def discount(api, order, sku, pct, reason="STAFF", text=None, approval=None):
    body = {"version": order["version"], "pct": pct}
    if reason is not None:
        body["reason_code"] = reason
    if text is not None:
        body["reason_text"] = text
    h = dict(api.h)
    if approval:
        h["X-Approval-Id"] = approval
    return api.c.put(f"/api/v1/orders/{order['id']}/lines/{api.product_id(sku)}/discount", headers=h, json=body)


@pytest.fixture
def m(a):
    return a.as_role("manager")


def r2(app, tenant="t-a"):
    with app.state.session_factory() as s:
        return next(c for c in reconcile.check(s, tenant)["checks"] if c["check"] == "R2.sale_totals")


def test_a_staff_discount_flows_from_bill_to_sale_receipt_and_reconciliation(a, app):
    a.open_drawer()
    o = open_bill(a, [("KOHV", 2), ("SAI", 1)])              # 2 × 2,50 + 1,99 = 6,99
    r = discount(a, o, "KOHV", 20)
    assert r.status_code == 200, r.text
    o = r.json()
    ln = next(x for x in o["lines"] if x["product_id"] == a.product_id("KOHV"))
    assert (ln["discount_pct"], ln["discount_reason"]) == (20, "STAFF")
    assert o["version"] > 1 and o["discount_free_pct"] == 10
    b = bill(a, o["id"])
    assert b["total_cents"] == 699 - 100
    q = a.post("/api/v1/sales/quote", {"lines": [
        {"product_id": a.product_id("KOHV"), "quantity": 2, "discount_pct": 20, "discount_reason": "STAFF"},
        {"product_id": a.product_id("SAI"), "quantity": 1}]}).json()
    assert q["total_cents"] == 599 and q["lines"][0]["discount_cents"] == 100   # the till shows the same number
    p = pay(a, o["id"], "card", 599, 599)
    assert p.status_code == 201, p.text
    sale_id = p.json()["bill"]["sale_id"]
    sale = a.get(f"/api/v1/sales/{sale_id}").json()
    assert sale["total_cents"] == 599
    receipt = a.get(f"/api/v1/sales/{sale_id}/receipt.txt").text
    assert "Soodustus 20% töötaja" in receipt and "-1,00 €" in receipt
    assert r2(app)["status"] == "ok"


def test_half_up_rounding_and_on_the_house(a):
    o = open_bill(a, [("SAI", 1), ("KOHV", 1)])
    o = discount(a, o, "SAI", 15, "REGULAR").json()          # 1,99 × 15 % = 0,2985 -> 0,30
    o = discount(a, o, "KOHV", 100, "COMPLAINT").json()      # on the house
    assert bill(a, o["id"])["total_cents"] == 199 - 30


def test_removing_a_discount_needs_no_reason(a):
    o = open_bill(a, [("KOHV", 2)])
    o = discount(a, o, "KOHV", 50, "PROMO").json()
    assert bill(a, o["id"])["total_cents"] == 250
    r = discount(a, o, "KOHV", None, reason=None)
    assert r.status_code == 200 and r.json()["lines"][0]["discount_pct"] is None
    assert bill(a, o["id"])["total_cents"] == 500


def test_the_discount_follows_the_quantity(a):
    o = open_bill(a, [("KOHV", 1)])
    o = discount(a, o, "KOHV", 10).json()
    o = a.c.put(f"/api/v1/orders/{o['id']}/lines", headers=a.h, json={"version": o["version"], "lines": [
        {"product_id": a.product_id("KOHV"), "quantity": 3}]}).json()
    assert o["lines"][0]["discount_pct"] == 10
    assert bill(a, o["id"])["total_cents"] == 750 - 75


def test_bad_discounts_are_refused(a):
    o = open_bill(a, [("KOHV", 1)])
    assert discount(a, o, "KOHV", 0).status_code == 422
    assert discount(a, o, "KOHV", 101).status_code == 422
    assert discount(a, o, "KOHV", 10, reason=None).status_code == 422       # a reason is required
    assert discount(a, o, "KOHV", 10, "BIRTHDAY").status_code == 422        # unknown reason
    assert discount(a, o, "KOHV", 10, "OTHER").status_code == 422           # "other" needs words
    assert discount(a, o, "KOHV", 10, "OTHER", text=" x ").status_code == 422
    assert discount(a, o, "SAI", 10).status_code == 404                     # not on the bill
    ok = discount(a, o, "KOHV", 10, "OTHER", text="sünnipäev")
    assert ok.status_code == 200, ok.text
    stale = discount(a, o, "KOHV", 20)                                       # old version
    assert stale.status_code == 409 and stale.json()["error"] == "order_changed"


def test_a_partly_paid_bill_takes_no_new_discount(a):
    o = open_bill(a, [("KOHV", 2)])
    assert pay(a, o["id"], "card", 100, 500).status_code == 201
    o = a.get(f"/api/v1/orders/{o['id']}").json()
    r = discount(a, o, "KOHV", 10)
    assert r.status_code == 409 and r.json()["error"] == "order_not_open"


def test_another_tenant_cannot_discount(a, b):
    o = open_bill(a, [("KOHV", 1)])
    r = b.c.put(f"/api/v1/orders/{o['id']}/lines/{a.product_id('KOHV')}/discount", headers=b.h,
                json={"version": o["version"], "pct": 50, "reason_code": "STAFF"})
    assert r.status_code == 404


def test_refunds_of_a_discounted_line_return_what_was_paid(a, m, app):
    a.open_drawer()
    o = open_bill(a, [("KOHV", 3)])                            # 7,50
    o = discount(a, o, "KOHV", 10).json()                      # -0,75 -> 6,75
    paid = pay(a, o["id"], "cash", 675, 675, tendered_cents=1000)
    assert paid.status_code == 201, paid.text
    sale_id = paid.json()["bill"]["sale_id"]
    first = m.refund(sale_id, [(1, 1)])
    assert first.status_code == 201, first.text
    assert first.json()["total_cents"] == 225                  # a third of what was paid, not 2,50
    rest = m.refund(sale_id, [(1, 2)])
    assert rest.json()["total_cents"] == 450                   # exactly 6,75 in all
    assert r2(app)["status"] == "ok"


def test_reconciliation_catches_a_line_whose_discount_does_not_add_up(a, app):
    a.open_drawer()
    o = discount(a, open_bill(a, [("KOHV", 2)]), "KOHV", 20).json()
    sale_id = pay(a, o["id"], "card", 400, 400).json()["bill"]["sale_id"]
    with app.state.session_factory() as s:
        s.execute(update(SaleLine).where(SaleLine.sale_id == sale_id).values(discount_cents=150))
        s.commit()
    bad = r2(app)
    assert bad["status"] == "fail" and "unit × qty − discount" in str(bad)
