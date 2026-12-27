"""F66: when a bill is moved, merged or split, what the kitchen is making follows it.

The floor map shows the kitchen's state at the table where the food goes, and the kitchen
screen names that table (with the old one beside it). SQLite and PostgreSQL (RLS).
"""

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select, update

from axar_pos.db import migrate
from axar_pos.models import AppendOnlyViolation, KitchenLineMove, KitchenTicketLine, OutboxEvent
from test_order_void import void
from test_orders import open_order, send, set_lines
from test_payments import bill, pay
from test_split_bill import split
from test_table_transfer import merge, move, r11

PG = bool(__import__("os").environ.get("AXAR_TEST_PG"))


def state(api, code):
    o = {t["code"]: t["open_order"] for t in api.get("/api/v1/tables").json()}[code]
    return o and (o["state"], o["cooking"])


def bill_at(api, code):
    o = {t["code"]: t["open_order"] for t in api.get("/api/v1/tables").json()}[code]
    return api.get(f"/api/v1/orders/{o['id']}").json()


def sent(api, code, items):
    r = send(api, set_lines(api, open_order(api, code), items).json())
    assert r.status_code == 201, r.text
    return r.json()["order"], r.json()["ticket"]


def ticket(api, no):
    return next(t for t in api.get("/api/v1/kitchen/tickets").json() if t["ticket_no"] == no)


def where(api, no):
    """[(quantity, sku's name, table)] of one ticket as the cook reads it."""
    t = ticket(api, no)
    return sorted((ln["quantity"], ln["product_id"], ln["to_table"] or t["table_name"]) for ln in t["lines"])


def done(api, tk):
    assert api.post(f"/api/v1/kitchen/tickets/{tk['id']}/ready").status_code == 200


def test_a_moved_bill_shows_its_new_table_on_the_kitchen_screen(a, app):
    o, tk = sent(a, "A1", [("SAI", 2)])
    assert (tk["table_name"], tk["moved_from"], tk["lines"][0]["to_table"]) == ("Laud A1", None, None)
    assert move(a, o, "A2").status_code == 200
    t = ticket(a, tk["ticket_no"])
    assert (t["table_name"], t["moved_from"], t["lines"][0]["to_table"]) == ("Laud A2", "Laud A1", None)
    assert state(a, "A1") is None and state(a, "A2") == ("kitchen", True)
    with app.state.session_factory() as s:
        assert [e.aggregate_id for e in s.scalars(select(OutboxEvent).where(
            OutboxEvent.type == "kitchen.ticket.moved"))] == [tk["id"]]                 # the screens re-read


def test_a_merged_bill_brings_its_food_to_the_other_table(a, app):
    o1, tk = sent(a, "A1", [("SAI", 2)])
    o2 = set_lines(a, open_order(a, "A2"), [("KOHV", 1)]).json()
    assert state(a, "A2") == ("open", False)
    assert merge(a, o1, o2).status_code == 200
    assert state(a, "A2") == ("kitchen", True)                                       # was "open": nobody took the food
    t = ticket(a, tk["ticket_no"])
    assert (t["table_name"], t["moved_from"]) == ("Laud A2", "Laud A1")
    done(a, tk)
    assert state(a, "A2") == ("ready", False)
    new = open_order(a, "A1")                                                        # the next guests
    assert state(a, "A1") == ("open", False) and new["id"] != o1["id"]
    assert r11(app)["status"] == "ok", r11(app)


def test_a_bill_merged_twice_and_moved_is_still_followed(a, app):
    o1, tk = sent(a, "A1", [("SAI", 1)])
    o2 = set_lines(a, open_order(a, "A2"), [("KOHV", 1)]).json()
    joined = merge(a, o1, o2).json()
    o3 = open_order(a, "A1")
    set_lines(a, o3, [("KOHV", 1)])
    assert merge(a, joined, bill_at(a, "A1")).status_code == 200
    assert state(a, "A2") is None and state(a, "A1") == ("kitchen", True)
    assert where(a, tk["ticket_no"]) == [(1, a.product_id("SAI"), "Laud A1")]
    assert move(a, bill_at(a, "A1"), "A2").status_code == 200
    assert state(a, "A2") == ("kitchen", True) and ticket(a, tk["ticket_no"])["table_name"] == "Laud A2"
    assert r11(app)["status"] == "ok", r11(app)


def test_split_units_are_cooked_for_the_table_they_went_to(a, app):
    sai, kohv = a.product_id("SAI"), a.product_id("KOHV")
    o, tk = sent(a, "A1", [("SAI", 3), ("KOHV", 1)])
    assert split(a, o, "A2", [("SAI", 1), ("KOHV", 1)]).status_code == 200
    assert where(a, tk["ticket_no"]) == sorted([(2, sai, "Laud A1"), (1, sai, "Laud A2"), (1, kohv, "Laud A2")])
    t = ticket(a, tk["ticket_no"])
    assert (t["table_name"], t["moved_from"]) == ("Laud A1", None)
    assert state(a, "A1") == ("kitchen", True) and state(a, "A2") == ("kitchen", True)
    done(a, tk)
    assert state(a, "A1") == ("ready", False) and state(a, "A2") == ("ready", False)
    with app.state.session_factory() as s:
        assert sum(s.scalars(select(KitchenTicketLine.quantity))) == 4               # nothing is made twice
    assert r11(app)["status"] == "ok", r11(app)


def test_a_table_whose_food_all_left_is_not_in_the_kitchen(a, app):
    o, tk = sent(a, "A1", [("SAI", 1)])
    o = set_lines(a, o, [("SAI", 1), ("KOHV", 1)]).json()                             # the coffee is not sent
    assert split(a, o, "A2", [("SAI", 1)]).status_code == 200
    assert state(a, "A1") == ("open", False) and state(a, "A2") == ("kitchen", True)
    t = ticket(a, tk["ticket_no"])
    assert (t["table_name"], t["moved_from"]) == ("Laud A2", "Laud A1")


def test_an_unsent_item_moves_without_touching_a_ticket(a, app):
    o, tk = sent(a, "A1", [("SAI", 1)])
    o = set_lines(a, o, [("SAI", 1), ("KOHV", 1)]).json()
    assert split(a, o, "A2", [("KOHV", 1)]).status_code == 200
    assert state(a, "A2") == ("open", False)
    assert where(a, tk["ticket_no"]) == [(1, a.product_id("SAI"), "Laud A1")]
    with app.state.session_factory() as s:
        assert not list(s.scalars(select(OutboxEvent).where(OutboxEvent.type == "kitchen.ticket.moved")))


def test_ready_food_keeps_its_state_and_the_newest_ticket_goes_first(a, app):
    o, first = sent(a, "A1", [("SAI", 2)])
    done(a, first)
    second = send(a, set_lines(a, o, [("SAI", 3)]).json()).json()["ticket"]
    assert split(a, bill_at(a, "A1"), "A2", [("SAI", 2)]).status_code == 200
    sai = a.product_id("SAI")
    assert where(a, second["ticket_no"]) == [(1, sai, "Laud A2")]
    assert where(a, first["ticket_no"]) == [(1, sai, "Laud A1"), (1, sai, "Laud A2")]
    assert state(a, "A1") == ("ready", False) and state(a, "A2") == ("ready", True)
    assert all(ln["ready"] for ln in ticket(a, first["ticket_no"])["lines"])


def test_split_units_are_voided_and_paid_at_their_own_table(a, app):
    o, tk = sent(a, "A1", [("SAI", 3)])
    assert split(a, o, "A2", [("SAI", 2)]).status_code == 200
    r = void(a, bill_at(a, "A2"), a.product_id("SAI"), 1)
    assert r.status_code == 201, r.text
    assert r.json()["ticket"]["table_name"] == "Laud A2"
    a.open_drawer()
    for code in ("A1", "A2"):
        oid = bill_at(a, code)["id"]
        due = bill(a, oid)["total_cents"]
        assert pay(a, oid, "card", due, due).status_code == 201
    assert where(a, tk["ticket_no"]) == [(1, a.product_id("SAI"), "Laud A1"), (2, a.product_id("SAI"), "Laud A2")]
    assert r11(app)["status"] == "ok", r11(app)


def test_a_refused_merge_or_split_leaves_the_ticket_alone(a, app):
    o1, tk = sent(a, "A1", [("SAI", 2)])
    o2 = set_lines(a, open_order(a, "A2"), [("KOHV", 1)]).json()
    assert merge(a, o1, dict(o2, version=99)).status_code == 409
    assert split(a, dict(o1, version=99), "A2", [("SAI", 1)]).status_code == 409
    assert where(a, tk["ticket_no"]) == [(2, a.product_id("SAI"), "Laud A1")]
    assert state(a, "A2") == ("open", False)


def test_a_cook_and_a_waiter_at_the_same_moment_lose_no_food(a, app):
    o, tk = sent(a, "A1", [("SAI", 3)])
    with ThreadPoolExecutor(2) as pool:
        cook = pool.submit(lambda: a.post(f"/api/v1/kitchen/tickets/{tk['id']}/ready"))
        waiter = pool.submit(lambda: split(a, o, "A2", [("SAI", 1)]))
        assert (cook.result().status_code, waiter.result().status_code) == (200, 200)
    assert where(a, tk["ticket_no"]) == [(1, a.product_id("SAI"), "Laud A2"), (2, a.product_id("SAI"), "Laud A1")]
    assert state(a, "A1") == ("ready", False) and state(a, "A2") == ("ready", False)


def moved_events(app):
    with app.state.session_factory() as s:
        return [e.aggregate_id for e in s.scalars(select(OutboxEvent).where(
            OutboxEvent.type == "kitchen.ticket.moved").order_by(OutboxEvent.recorded_seq))]


def test_every_way_to_another_table_wakes_the_kitchen_screen_once(a, app):
    o, tk = sent(a, "A1", [("SAI", 2), ("KOHV", 1)])
    assert split(a, o, "A2", [("SAI", 1), ("KOHV", 1)]).status_code == 200              # two lines, one ticket
    assert moved_events(app) == [tk["id"]]
    assert merge(a, bill_at(a, "A1"), bill_at(a, "A2")).status_code == 200
    assert moved_events(app) == [tk["id"]] * 2


def test_a_table_whose_food_left_can_still_be_split_and_merged(a, app):
    sai, kohv = a.product_id("SAI"), a.product_id("KOHV")
    o, first = sent(a, "A1", [("SAI", 1), ("KOHV", 1)])
    assert split(a, o, "A2", [("SAI", 1)]).status_code == 200
    t = ticket(a, first["ticket_no"])
    assert (t["table_name"], t["moved_from"]) == ("Laud A1", None)                       # the coffee is still for A1
    assert where(a, first["ticket_no"]) == sorted([(1, sai, "Laud A2"), (1, kohv, "Laud A1")])
    second = send(a, set_lines(a, bill_at(a, "A1"), [("KOHV", 1), ("SAI", 1)]).json()).json()["ticket"]
    assert split(a, bill_at(a, "A1"), "A2", [("SAI", 1)]).status_code == 200
    assert where(a, second["ticket_no"]) == [(1, sai, "Laud A2")]
    assert merge(a, bill_at(a, "A1"), bill_at(a, "A2")).status_code == 200
    assert {x[2] for x in where(a, first["ticket_no"])} == {"Laud A2"}
    assert r11(app)["status"] == "ok", r11(app)


def test_a_voided_unit_does_not_travel_with_the_guest(a, app):
    o, tk = sent(a, "A1", [("SAI", 3), ("KOHV", 1)])
    assert void(a, o, a.product_id("SAI"), 1).status_code == 201
    o = set_lines(a, bill_at(a, "A1"), [("SAI", 3), ("KOHV", 1)]).json()                 # 2 sent, 1 new
    assert split(a, o, "A2", [("SAI", 3)]).status_code == 200
    assert (2, a.product_id("SAI"), "Laud A2") in where(a, tk["ticket_no"])
    assert r11(app)["status"] == "ok", r11(app)


def test_the_record_is_append_only_and_checked(a, app):
    o, tk = sent(a, "A1", [("SAI", 2)])
    assert split(a, set_lines(a, o, [("SAI", 2), ("KOHV", 1)]).json(), "A2", [("SAI", 1)]).status_code == 200
    there = bill_at(a, "A2")["id"]
    with app.state.session_factory() as s:
        m = s.scalar(select(KitchenLineMove))
        assert (m.quantity, m.from_order_id, m.to_order_id) == (1, o["id"], there)
        m.quantity = 2
        with pytest.raises(AppendOnlyViolation):
            s.flush()
        s.rollback()
    assert r11(app)["status"] == "ok", r11(app)
    with app.state.admin_engine.begin() as c:                                        # a row nobody could have made
        c.execute(update(KitchenLineMove).values(quantity=3))
    assert "more units left a bill" in str(r11(app))


@pytest.mark.skipif(PG, reason="SQLite tills upgrade in place")
def test_an_existing_till_database_gets_the_table_and_keeps_its_tickets(a, app):
    o, tk = sent(a, "A1", [("SAI", 1)])
    with app.state.admin_engine.begin() as c:
        c.exec_driver_sql("DROP TABLE kitchen_line_moves")
    migrate(app.state.admin_engine)
    migrate(app.state.admin_engine)                                                 # a restart changes nothing
    assert state(a, "A1") == ("kitchen", True)
    assert merge(a, o, open_order(a, "A2")).status_code == 200
    assert state(a, "A2") == ("kitchen", True)
