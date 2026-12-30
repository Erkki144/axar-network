"""Several bills at one table (owner 29.12, "arve jagamine"): a guest pays for what they had, the rest stays on the
table. Kohv 2,50, Saiake 1,99. While anything is unpaid the table is never free and never without its own bill.
SQLite and PostgreSQL (RLS)."""

import concurrent.futures
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select
from test_bill_same_item_twice import ok
from test_orders import open_order, send, set_lines, table_id
from test_payments import bill, pay
from test_table_transfer import r11

from axar_pos.models import Order, OutboxEvent, Sale


def part(api, o, items):
    return api.post(f"/api/v1/orders/{o['id']}/split", {"version": o["version"], "lines": [
        {"product_id": api.product_id(sku), "quantity": q} for sku, q in items]})


def table(api, code="A1"):
    return next(t for t in api.get("/api/v1/tables").json() if t["code"] == code)["open_order"]


def get(api, oid):
    return ok(api.get(f"/api/v1/orders/{oid}"))


def dinner(a, code="A1"):
    """3 × Kohv + 2 × Saiake = 11,48, all in the kitchen."""
    return ok(send(a, ok(set_lines(a, open_order(a, code), [("KOHV", 3), ("SAI", 2)]))), 201)["order"]


def cash(a, o, tendered):
    return a.post(f"/api/v1/orders/{o['id']}/pay-cash", {"version": o["version"], "register_id": a.register_id(),
                                                      "tendered_cents": tendered}, headers={"Idempotency-Key": str(uuid.uuid4())})


def merge(a, src, dst):
    return a.post(f"/api/v1/orders/{src['id']}/merge", {"version": src["version"], "target_order_id": dst["id"],
                                                      "target_version": dst["version"]})


def test_a_guest_pays_for_what_they_had_and_the_rest_stays_on_the_table(a, app):
    a.open_drawer()
    o = dinner(a)
    seen = ok(a.post(f"/api/v1/orders/{o['id']}/split/preview", {"version": o["version"], "lines": [
        {"product_id": a.product_id("KOHV"), "quantity": 1}, {"product_id": a.product_id("SAI"), "quantity": 1}]}))
    assert seen == {"part_cents": 449, "left_cents": 699}
    assert get(a, o["id"])["version"] == o["version"]                              # only looked
    left = ok(part(a, o, [("KOHV", 1), ("SAI", 1)]))
    mine = get(a, left["split_to"])
    assert (mine["part_of"], mine["table_id"], left["part_of"]) == (o["id"], o["table_id"], None)
    assert [(b["id"], b["item_count"], b["remaining_cents"]) for b in left["bills"]] == [(o["id"], 3, 699), (mine["id"], 2, 449)]
    assert [x["sent_quantity"] for x in mine["lines"]] == [1, 1]                   # already in the kitchen, not sent again
    t = table(a)
    assert (t["id"], t["bills"], t["item_count"], t["state"]) == (o["id"], 2, 5, "kitchen")
    sale = ok(cash(a, mine, 500), 201)
    assert (sale["total_cents"], sale["cash_due_cents"], sale["change_cents"]) == (449, 450, 50)
    t = table(a)
    assert (t["id"], t["bills"], t["item_count"]) == (o["id"], 1, 3)
    assert ok(pay(a, o["id"], "card", 699, 699), 201)["bill"]["status"] == "paid"
    assert table(a) is None and r11(app)["status"] == "ok"


@pytest.mark.parametrize("how", ["pay-cash", "card"])
def test_the_tables_own_bill_is_paid_first_and_the_guests_bills_keep_the_table(a, app, clock, how):
    a.open_drawer()
    o = dinner(a)
    first = ok(part(a, o, [("KOHV", 1)]))["split_to"]
    clock.at += timedelta(minutes=1)
    second = ok(part(a, get(a, o["id"]), [("KOHV", 1)]))["split_to"]
    if how == "card":
        ok(pay(a, o["id"], "card", 648, 648), 201)                                 # 2,50 + 2 × 1,99
    else:
        ok(cash(a, get(a, o["id"]), 650), 201)
    t = table(a)
    assert (t["id"], t["bills"]) == (first, 2)
    assert (get(a, first)["part_of"], get(a, second)["part_of"]) == (None, first)
    assert ok(a.post(f"/api/v1/tables/{table_id(a, 'A1')}/order"))["id"] == first     # tapping the table finds it
    ok(pay(a, first, "card", 250, 250), 201)
    assert table(a)["id"] == second
    ok(pay(a, second, "card", 250, 250), 201)
    assert table(a) is None and r11(app)["status"] == "ok"
    with app.state.session_factory() as s:
        assert sum(s.scalars(select(Sale.total_cents))) == 1148


def test_put_back_and_the_bill_is_as_it_was(a, app):
    o = dinner(a)
    left = ok(part(a, o, [("KOHV", 2), ("SAI", 1)]))
    back = ok(merge(a, get(a, left["split_to"]), left))
    assert sorted((x["quantity"], x["sent_quantity"]) for x in back["lines"]) == [(2, 2), (3, 3)]
    assert back["bills"] == [] and bill(a, o["id"])["total_cents"] == 1148 and r11(app)["status"] == "ok"


def test_the_table_moves_with_all_its_bills_and_one_guest_alone(a, app):
    o = dinner(a)
    left = ok(part(a, o, [("KOHV", 1)]))
    ok(a.post(f"/api/v1/orders/{o['id']}/move", {"version": left["version"], "table_id": table_id(a, "A2")}))
    mine = get(a, left["split_to"])
    assert table(a) is None and (table(a, "A2")["id"], table(a, "A2")["bills"]) == (o["id"], 2)
    assert (mine["table_id"], mine["part_of"]) == (table_id(a, "A2"), o["id"])
    ok(a.post(f"/api/v1/orders/{mine['id']}/move", {"version": mine["version"], "table_id": table_id(a, "A1")}))
    assert (table(a)["id"], table(a)["bills"], table(a, "A2")["bills"]) == (mine["id"], 1, 1)
    assert get(a, mine["id"])["part_of"] is None
    tickets = a.get("/api/v1/kitchen/tickets").json()
    assert "Laud" in str(tickets) and r11(app)["status"] == "ok"


def test_a_table_joins_another_and_its_guests_bills_come_along(a, app):
    o = dinner(a)
    left = ok(part(a, o, [("KOHV", 1)]))
    other = ok(set_lines(a, open_order(a, "A2"), [("SAI", 1)]))
    ok(merge(a, left, other))
    assert table(a) is None
    assert (table(a, "A2")["id"], table(a, "A2")["bills"], table(a, "A2")["item_count"]) == (other["id"], 2, 6)
    assert get(a, left["split_to"])["part_of"] == other["id"]
    # and the table's own bill into one of its guests' bills: that one is the table's now
    whole = ok(merge(a, get(a, other["id"]), get(a, left["split_to"])))
    assert (whole["part_of"], whole["bills"], table(a, "A2")["id"]) == (None, [], left["split_to"])


def test_what_is_refused(a, b):
    a.open_drawer()
    o = dinner(a)
    assert part(a, o, [("KOHV", 3), ("SAI", 2)]).status_code == 422                 # everything: pay the bill
    assert part(a, o, [("KOHV", 4)]).status_code == 422
    assert b.post(f"/api/v1/orders/{o['id']}/split", {"version": o["version"], "lines": [
        {"product_id": a.product_id("KOHV"), "quantity": 1}]}).status_code == 404
    left = ok(part(a, o, [("KOHV", 1)]))
    assert part(a, o, [("KOHV", 1)]).status_code == 409                             # seen before the change
    old = {"version": o["version"], "lines": [{"product_id": a.product_id("KOHV"), "quantity": 1}]}
    assert a.post(f"/api/v1/orders/{o['id']}/split/preview", old).status_code == 409
    counter = ok(a.post(f"/api/v1/registers/{a.register_id()}/express-order"))
    counter = ok(set_lines(a, counter, [("KOHV", 2)]))
    assert part(a, counter, [("KOHV", 1)]).status_code == 422
    # the table is not free for another bill, and money keeps a part where it is
    ok(pay(a, left["split_to"], "cash", 100, 250, tendered_cents=100), 201)
    assert merge(a, get(a, left["split_to"]), left).status_code == 409
    move = a.post(f"/api/v1/orders/{ok(set_lines(a, open_order(a, 'A2'), [('SAI', 1)]))['id']}/move",
                  {"version": 2, "table_id": table_id(a, "A1")})
    assert move.status_code == 409 and move.json()["error"] == "table_occupied"


def test_everything_ready_is_carried_to_the_table_with_one_tap(a, app):
    o = dinner(a)
    ok(part(a, o, [("KOHV", 1)]))
    for t in a.get("/api/v1/kitchen/tickets").json():
        ok(a.post(f"/api/v1/kitchen/tickets/{t['id']}/ready"))
    assert table(a)["state"] == "ready"
    ok(a.post(f"/api/v1/orders/{o['id']}/delivered"))
    assert table(a)["state"] == "open"


def test_the_bill_shown_before_paying_is_no_receipt(a, app):
    a.open_drawer()
    o = dinner(a)
    text = a.get(f"/api/v1/orders/{o['id']}/bill.txt").text
    assert "EI OLE TŠEKK" in text and "Tšekk nr" not in text and "11,48" in text and "11,50" in text
    ok(pay(a, o["id"], "cash", 500, 1148, tendered_cents=500), 201)
    text = a.get(f"/api/v1/orders/{o['id']}/bill.txt").text
    assert "Tasutud" in text and "6,48" in text
    ok(pay(a, o["id"], "card", 648, 1148), 201)
    assert a.get(f"/api/v1/orders/{o['id']}/bill.txt").status_code == 409


def test_two_tills_close_the_bills_of_a_table_at_the_same_moment(a, app):
    """Whichever comes first: every bill is paid once and the table ends free; never two bills of one table."""
    a.open_drawer()
    for _ in range(4):
        o = dinner(a)
        ids = [ok(part(a, get(a, o["id"]), [("KOHV", 1)]))["split_to"] for _ in range(2)]
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            done = list(pool.map(lambda x: pay(a, x[0], "card", x[1], x[1]).status_code, [(o["id"], 648), (ids[0], 250), (ids[1], 250)]))
        for oid, code, cents in zip([o["id"], *ids], done, (648, 250, 250)):
            if code != 201:                                                        # refused or busy: nothing was taken
                assert code in (409, 503) and bill(a, oid)["remaining_cents"] == cents
                ok(pay(a, oid, "card", cents, cents), 201)
        assert table(a) is None
    with app.state.session_factory() as s:
        assert {x.status for x in s.scalars(select(Order))} == {"paid"}
        versions = [(e.aggregate_id, e.aggregate_version, e.type) for e in s.scalars(select(OutboxEvent).where(OutboxEvent.aggregate_type == "order"))]
        assert len(versions) == len(set(versions))


def test_an_empty_bill_of_a_table_with_a_guests_bill_is_not_a_free_table(a, app):
    o = ok(set_lines(a, open_order(a, "A1"), [("KOHV", 2)]))
    left = ok(part(a, o, [("KOHV", 1)]))
    emptied = ok(set_lines(a, left, []))
    other = ok(set_lines(a, open_order(a, "A2"), [("SAI", 1)]))
    r = a.post(f"/api/v1/orders/{other['id']}/move", {"version": other["version"], "table_id": table_id(a, "A1")})
    assert (r.status_code, r.json()["error"]) == (409, "table_occupied")
    ok(a.post(f"/api/v1/orders/{o['id']}/release", {"version": emptied["version"]}))
    assert (table(a)["id"], table(a)["bills"]) == (left["split_to"], 1)              # the guest still has to pay
