"""A discount on a whole bill and on a counter sale (owner 29.12). Kohv 2,50 and Saiake 1,99. Every cent is written
out. SQLite and PostgreSQL (RLS)."""

import uuid
from datetime import timedelta

import pytest
from test_auth import open_drawer, settings as real_settings, shop, world  # noqa: F401 - fixtures
from test_bill_same_item_twice import ok
from test_discount_approval import table_bill
from test_edge_setup import central, make_till, till  # noqa: F401 - fixtures
from test_eat_in_or_away import made_at_the_bar, tickets
from test_payments import bill, pay
from test_till_bills import deliver, failed_checks, kati, reg, start_bill, waiting  # noqa: F401 - fixtures

from axar_pos.models import Approval, Order, Payment, PosSettings, Sale


@pytest.fixture
def settings(request, clock, database_urls):
    from axar_pos.config import Settings
    if "shop" in request.fixturenames:
        return real_settings.__wrapped__(clock, database_urls)
    return Settings(database_url=database_urls[0], admin_database_url=database_urls[1], demo_identity=True, clock=clock)


def off(c, o, pct, reason="STAFF", headers=None, **kw):
    return c.put(f"/api/v1/orders/{o['id']}/discount", {
        "version": o["version"], "pct": pct, **({"reason_code": reason} if reason else {}), **kw}, *([headers] if headers else []))


def counter(a, rows, **kw):
    o = ok(a.post(f"/api/v1/registers/{a.register_id()}/express-order"))
    return ok(a.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], **kw, "lines": [
        {"product_id": a.product_id(sku), "quantity": q} for sku, q in rows]}))


def cash(a, o, tendered, key=None):
    return a.post(f"/api/v1/orders/{o['id']}/pay-cash", {"version": o["version"], "register_id": a.register_id(),
                                                      "tendered_cents": tendered}, headers={"Idempotency-Key": key or str(uuid.uuid4())})


def pcts(o):
    return [x["discount_pct"] for x in o["lines"]]


def test_a_counter_sale_with_a_discount_paid_in_cash(a, app):
    made_at_the_bar(a, app)
    a.open_drawer()
    o = ok(off(a, counter(a, [("KOHV", 2), ("SAI", 1)], away=True), 10))
    assert pcts(o) == [10, 10]
    sale = ok(cash(a, o, 1000), 201)
    # 5,00 - 0,50 and 1,99 - 0,20 = 6,29; rounded to 6,30
    assert [x["gross_cents"] for x in sale["lines"]] == [450, 179]
    assert (sale["total_cents"], sale["cash_due_cents"], sale["change_cents"], sale["away"]) == (629, 630, 370, True)
    assert tickets(a) == [(True, ["Kohv", "Saiake"])]                   # written with the sale, once
    assert "Soodustus 10% töötaja" in a.get(f"/api/v1/sales/{sale['id']}/receipt.txt").text
    nxt = ok(a.post(f"/api/v1/registers/{a.register_id()}/express-order"))
    assert nxt["id"] != o["id"] and nxt["lines"] == []


def test_a_discount_given_to_an_abandoned_basket_never_reaches_the_next_customer(a):
    a.open_drawer()
    o = ok(off(a, counter(a, [("KOHV", 1)]), 50))
    again = counter(a, [("KOHV", 1)])
    assert again["id"] == o["id"] and pcts(again) == [None]
    assert bill(a, o["id"])["total_cents"] == 250


def test_a_whole_table_bill_replaces_and_takes_away_what_the_lines_had(a):
    from test_discounts import discount, open_bill
    a.open_drawer()
    o = ok(discount(a, open_bill(a, [("KOHV", 2), ("SAI", 1)]), "KOHV", 50))
    o = ok(off(a, o, 15, "REGULAR"))
    assert pcts(o) == [15, 15] and bill(a, o["id"])["total_cents"] == 425 + 169     # 5,00 - 0,75; 1,99 - 0,30
    o = ok(off(a, o, None, reason=None))
    assert pcts(o) == [None, None] and bill(a, o["id"])["total_cents"] == 699


def test_on_the_house_is_a_sale_of_nothing(a):
    a.open_drawer()
    o = ok(off(a, counter(a, [("KOHV", 1)]), 100, "COMPLAINT"))
    sale = ok(cash(a, o, 0), 201)
    assert (sale["total_cents"], sale["cash_due_cents"], sale["change_cents"]) == (0, 0, 0)


def test_what_is_refused(a, b):
    a.open_drawer()
    empty = ok(a.post(f"/api/v1/registers/{a.register_id()}/express-order"))
    assert off(a, empty, 10).status_code == 422
    o = counter(a, [("KOHV", 2)])
    for pct, reason, kw in ((0, "STAFF", {}), (101, "STAFF", {}), (10, None, {}), (10, "OTHER", {}), (10, "OTHER", {"reason_text": " x "})):
        assert off(a, o, pct, reason, **kw).status_code == 422
    assert off(b, o, 10).status_code == 404
    new = ok(off(a, o, 10))
    assert off(a, o, 20).status_code == 409                       # seen before the change
    assert pay(a, o["id"], "card", 100, 450).status_code == 201
    r = off(a, ok(a.get(f"/api/v1/orders/{new['id']}")), 20)
    assert r.status_code == 409 and r.json()["error"] == "order_not_open"


def test_above_the_limit_a_manager_approves_this_bill_as_it_stands(shop):
    till_, (o, pid) = shop["till"], table_bill(shop)

    def give(order, pct, approval=None):
        return off(till_, order, pct, headers={"X-Approval-Id": approval} if approval else None)

    def approve(order, pct, pin="7351"):
        return till_.post("/api/v1/auth/approvals", {"action": "bill_discount", "approver_id": shop["manager"], "pin": pin,
                                                     "request": {"order_id": order["id"], "version": order["version"], "pct": pct,
                                                                 "reason_code": "STAFF"}})
    o = ok(give(o, 10))
    assert give(o, 30).status_code == 403
    assert approve(o, 30, pin="0000").status_code == 401
    word = approve(o, 30).json()["approval_id"]
    assert give(o, 40, word).status_code == 403                                    # approved 30
    more = ok(till_.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "lines": [
        {"product_id": pid, "quantity": 9}]}))
    assert give(more, 30, word).status_code == 403                                 # the bill grew after the manager looked
    word = approve(more, 30).json()["approval_id"]
    done = ok(give(more, 30, word))
    assert set(pcts(done)) == {30}
    assert give(done, 30, word).status_code == 403                                 # one approval, one discount
    with shop["w"].app.state.session_factory() as s:
        assert s.get(Approval, word).used_at is not None


@pytest.mark.parametrize(("pct", "due"), [(10, 450), (None, 500)])
def test_a_bill_paid_with_the_cash_button_without_the_centre_is_recorded_there(shop, till, kati, pct, due):
    """F192: „Sularaha“ sent a bill's discount and held price to the centre as a plain sale: it was never accepted."""
    open_drawer(kati, reg(till), 1_000)
    till.up = False
    order = start_bill(kati, till, 2)
    o = kati.c.get(f"/api/v1/orders/{order}", headers=kati.h).json()
    if pct:
        o = ok(off(kati, o, pct))
    made = shop["w"].clock()
    ok(kati.post(f"/api/v1/orders/{order}/pay-cash", {"version": o["version"], "register_id": reg(till), "tendered_cents": 1000},
                 {"Idempotency-Key": str(uuid.uuid4())}), 201)
    shop["w"].clock.at += timedelta(hours=1)
    till.up = True
    assert deliver(till) == ["acked"] * 2 and waiting(shop) == []
    [s] = central(shop, Sale)
    assert (s.total_cents, s.cash_due_cents, s.tendered_cents, s.change_cents, s.payment_method, s.created_at) == \
        (due, due, 1000, 1000 - due, "cash", made)
    [there] = central(shop, Order)
    assert (there.id, there.status, [(x.discount_pct, x.discount_by) for x in there.lines]) == \
        (order, "paid", [(pct, shop["cashier"] if pct else None)])
    assert [(p.method, p.amount_cents) for p in central(shop, Payment)] == [("cash", due)]
    assert failed_checks(shop) == []


def test_on_the_house_without_the_centre(shop, till, kati):
    for app in (shop["w"].app, till.app):
        with app.state.session_factory.begin() as s:
            s.merge(PosSettings(tenant_id="t-a", discount_free_pct=100, updated_at=shop["w"].clock(), updated_by="test"))
    open_drawer(kati, reg(till), 1_000)
    till.up = False
    order = start_bill(kati, till, 1)
    o = ok(off(kati, kati.c.get(f"/api/v1/orders/{order}", headers=kati.h).json(), 100, "COMPLAINT"))
    ok(kati.post(f"/api/v1/orders/{order}/pay-cash", {"version": o["version"], "register_id": reg(till), "tendered_cents": 0},
                 {"Idempotency-Key": str(uuid.uuid4())}), 201)
    till.up = True
    assert deliver(till) == ["acked"] * 2 and waiting(shop) == []
    assert [(s.total_cents, s.cash_due_cents) for s in central(shop, Sale)] == [(0, 0)]
    assert failed_checks(shop) == []
