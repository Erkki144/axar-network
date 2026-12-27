"""Owner 08.12 ("jaga arve toodete järgi"): some items of an open bill go to another table.

A free table gets a new bill with them; a table with an open bill gets them added. The
kitchen units move with them (tickets stay where printed, R11 and voids follow the
``order_line_moves`` record). No money moves: the two bills owe exactly what they owed.
SQLite and PostgreSQL (RLS).
"""

from sqlalchemy import select

from axar_pos.models import KitchenTicketLine, OrderLineMove, OutboxEvent
from test_order_void import void
from test_orders import open_order, send, set_lines, table_id
from test_payments import bill, pay
from test_table_transfer import r11


def split(api, order, code, items):
    return api.post(f"/api/v1/orders/{order['id']}/split", {
        "version": order["version"], "table_id": table_id(api, code),
        "lines": [{"product_id": api.product_id(sku), "quantity": q} for sku, q in items]})


def lines_of(api, oid):
    o = api.get(f"/api/v1/orders/{oid}").json()
    return {ln["product_id"]: (ln["quantity"], ln["sent_quantity"]) for ln in o["lines"]}


def test_a_guests_items_go_to_a_free_table_with_their_kitchen_state(a, app):
    o = send(a, set_lines(a, open_order(a, "A1"), [("SAI", 3), ("KOHV", 2)]).json()).json()["order"]
    total = bill(a, o["id"])["total_cents"]
    r = split(a, o, "A2", [("SAI", 1), ("KOHV", 1)])
    assert r.status_code == 200, r.text
    src = r.json()
    assert src["id"] == o["id"] and src["version"] == o["version"] + 1
    assert lines_of(a, o["id"]) == {a.product_id("SAI"): (2, 2), a.product_id("KOHV"): (1, 1)}
    new = {t["code"]: t["open_order"] for t in a.get("/api/v1/tables").json()}["A2"]
    assert lines_of(a, new["id"]) == {a.product_id("SAI"): (1, 1), a.product_id("KOHV"): (1, 1)}
    assert bill(a, o["id"])["total_cents"] + bill(a, new["id"])["total_cents"] == total
    assert r11(app)["status"] == "ok", r11(app)
    with app.state.session_factory() as s:
        moves = sorted((m.product_id, m.quantity, m.sent_quantity, m.moved_by) for m in s.scalars(select(OrderLineMove)))
    assert moves == sorted([(a.product_id("SAI"), 1, 1, "kassa1"), (a.product_id("KOHV"), 1, 1, "kassa1")])


def test_items_join_an_open_bill_and_both_tables_pay_their_own(a, app):
    o1 = send(a, set_lines(a, open_order(a, "A1"), [("SAI", 2), ("KOHV", 1)]).json()).json()["order"]
    o2 = set_lines(a, open_order(a, "A2"), [("SAI", 1)]).json()                 # A2: one SAI, not sent yet
    r = split(a, o1, "A2", [("SAI", 1)])
    assert r.status_code == 200, r.text
    assert lines_of(a, o2["id"]) == {a.product_id("SAI"): (2, 1)}               # one sent + one unsent
    assert send(a, a.get(f"/api/v1/orders/{o2['id']}").json()).status_code == 201   # only the unsent one goes
    with app.state.session_factory() as s:
        assert sum(s.scalars(select(KitchenTicketLine.quantity))) == 4           # 3 (A1) + 1 (A2): no double
    assert r11(app)["status"] == "ok", r11(app)
    a.open_drawer()
    for oid in (o1["id"], o2["id"]):
        due = bill(a, oid)["total_cents"]
        assert pay(a, oid, "card", due, due).status_code == 201
    assert r11(app)["status"] == "ok", r11(app)


def test_a_void_after_the_split_goes_to_the_kitchen_that_made_it(a, app):
    o = send(a, set_lines(a, open_order(a, "A1"), [("SAI", 2), ("KOHV", 1)]).json()).json()["order"]
    assert split(a, o, "A2", [("SAI", 1)]).status_code == 200
    new = {t["code"]: t["open_order"] for t in a.get("/api/v1/tables").json()}["A2"]
    new = a.get(f"/api/v1/orders/{new['id']}").json()
    r = void(a, new, a.product_id("SAI"), 1)
    assert r.status_code == 201, r.text
    assert r11(app)["status"] == "ok", r11(app)
    assert a.get(f"/api/v1/orders/{new['id']}").json()["lines"] == []


def test_bad_splits_are_refused_and_change_nothing(a, app):
    o = set_lines(a, open_order(a, "A1"), [("SAI", 2), ("KOHV", 1)]).json()
    with app.state.session_factory() as s:
        events_before = s.query(OutboxEvent).count()
    assert split(a, o, "A2", [("SAI", 3)]).status_code == 422                      # more than on the bill
    assert split(a, o, "A2", [("RAAMAT", 1)]).status_code == 422                   # not on the bill
    assert split(a, o, "A1", [("SAI", 1)]).status_code == 422                      # same table
    r = split(a, o, "A2", [("SAI", 2), ("KOHV", 1)])                               # everything: use "Tõsta"
    assert r.status_code == 422 and "whole bill" in r.text
    assert a.post(f"/api/v1/orders/{o['id']}/split", {"version": o["version"], "table_id": table_id(a, "A2"),
                                                       "lines": []}).status_code == 422
    assert a.post(f"/api/v1/orders/{o['id']}/split", {"version": o["version"], "table_id": table_id(a, "A2"),
                                                       "lines": [{"product_id": a.product_id("SAI"),
                                                                  "quantity": 0}]}).status_code == 422
    r = split(a, dict(o, version=o["version"] - 1), "A2", [("SAI", 1)])           # stale version
    assert r.status_code == 409 and r.json()["error"] == "order_changed"
    assert lines_of(a, o["id"]) == {a.product_id("SAI"): (2, 0), a.product_id("KOHV"): (1, 0)}
    assert {t["code"]: t["open_order"] for t in a.get("/api/v1/tables").json()}["A2"] is None
    with app.state.session_factory() as s:
        assert s.query(OutboxEvent).count() == events_before
        assert s.query(OrderLineMove).count() == 0


def test_no_split_of_a_partly_paid_bill_or_into_one(a):
    o1 = set_lines(a, open_order(a, "A1"), [("KOHV", 2)]).json()
    o2 = set_lines(a, open_order(a, "A2"), [("SAI", 2)]).json()
    assert pay(a, o1["id"], "card", 100, 500).status_code == 201
    o1 = a.get(f"/api/v1/orders/{o1['id']}").json()
    r = split(a, o1, "A2", [("KOHV", 1)])
    assert r.status_code == 409 and r.json()["error"] == "order_not_open"
    r = split(a, o2, "A1", [("SAI", 1)])                                           # A1 is partly paid
    assert r.status_code == 409 and r.json()["error"] == "order_not_open"
    assert lines_of(a, o2["id"]) == {a.product_id("SAI"): (2, 0)}


def test_a_split_that_would_change_the_amount_owed_is_refused(a):
    """AION #126: 2 × SAI at 50 % = 1,99 as one line, 1,00 + 1,00 as two."""
    from test_discounts import discount
    o = discount(a, set_lines(a, open_order(a, "A1"), [("SAI", 2), ("KOHV", 1)]).json(), "SAI", 50).json()
    total = bill(a, o["id"])["total_cents"]
    r = split(a, o, "A2", [("SAI", 1)])
    assert r.status_code == 409 and r.json()["error"] == "lines_conflict" and "amount owed" in r.text
    assert bill(a, o["id"])["total_cents"] == total
    r = split(a, a.get(f"/api/v1/orders/{o['id']}").json(), "A2", [("SAI", 2)])   # the whole line keeps its discount
    assert r.status_code == 200, r.text
    new = {t["code"]: t["open_order"] for t in a.get("/api/v1/tables").json()}["A2"]
    assert a.get(f"/api/v1/orders/{new['id']}").json()["lines"][0]["discount_pct"] == 50
    assert bill(a, o["id"])["total_cents"] + bill(a, new["id"])["total_cents"] == total


def test_a_line_that_differs_only_in_its_discount_is_refused(a):
    """Another note or course goes beside it (test_bill_same_item_twice.py); a discount alone does not."""
    from test_discounts import discount
    o1 = set_lines(a, open_order(a, "A1"), [("SAI", 2)]).json()
    o2 = discount(a, set_lines(a, open_order(a, "A2"), [("SAI", 1)]).json(), "SAI", 10).json()
    r = split(a, o1, "A2", [("SAI", 1)])
    assert r.status_code == 409 and r.json()["error"] == "lines_conflict"
    assert lines_of(a, o2["id"]) == {a.product_id("SAI"): (1, 0)}


def test_another_tenant_cannot_split_or_reach_its_tables(a, b):
    o = set_lines(a, open_order(a, "A1"), [("SAI", 2)]).json()
    r = b.post(f"/api/v1/orders/{o['id']}/split", {"version": o["version"], "table_id": table_id(b, "B1"),
                                                    "lines": [{"product_id": a.product_id("SAI"), "quantity": 1}]})
    assert r.status_code == 404
    r = a.post(f"/api/v1/orders/{o['id']}/split", {"version": o["version"], "table_id": table_id(b, "B1"),
                                                    "lines": [{"product_id": a.product_id("SAI"), "quantity": 1}]})
    assert r.status_code == 404
    assert lines_of(a, o["id"]) == {a.product_id("SAI"): (2, 0)}
