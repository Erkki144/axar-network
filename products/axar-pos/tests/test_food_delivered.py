"""F67: a waiter marks ready food as taken to the table, so the floor map shows only what still waits.
SQLite and PostgreSQL (RLS)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from axar_pos.models import AppendOnlyViolation, KitchenLineDelivery, KitchenTicket, OutboxEvent
from test_kitchen_follows_bill import bill_at, done, sent, state, ticket
from test_kitchen_routes import ready, setup_zoo
from test_orders import send, set_lines
from test_payments import bill, pay
from test_split_bill import split
from test_table_transfer import merge, move, r11


def deliver(api, code):
    return api.post(f"/api/v1/orders/{bill_at(api, code)['id']}/delivered")


def events(app, kind):
    with app.state.session_factory() as s:
        return len(list(s.scalars(select(OutboxEvent).where(OutboxEvent.type == f"kitchen.ticket.{kind}"))))


def test_the_table_is_clear_after_the_food_is_taken_and_shows_the_next_dish(a, app):
    o, tk = sent(a, "A1", [("SAI", 2)])
    done(a, tk)
    assert state(a, "A1") == ("ready", False)
    r = deliver(a, "A1")
    assert (r.status_code, r.json()["delivered"]) == (200, 2), r.text
    assert state(a, "A1") == ("open", False) and ticket(a, tk["ticket_no"])["status"] == "served"
    assert ticket(a, tk["ticket_no"])["lines"][0]["quantity"] == 2                       # the ticket itself is whole
    assert deliver(a, "A1").json()["delivered"] == 0 and events(app, "served") == 1      # a second tap
    nxt = send(a, set_lines(a, bill_at(a, "A1"), [("SAI", 3)]).json()).json()["ticket"]
    assert state(a, "A1") == ("kitchen", True)
    done(a, nxt)
    assert state(a, "A1") == ("ready", False)                                            # was hidden before
    assert r11(app)["status"] == "ok", r11(app)


def test_only_the_ready_part_is_taken(a, app):
    grill, bar = setup_zoo(a, app)
    o, tk = sent(a, "A1", [("SAI", 1), ("KOHV", 1)])
    assert deliver(a, "A1").json()["delivered"] == 0 and state(a, "A1") == ("kitchen", True)
    assert ready(a, tk["id"], bar).status_code == 200
    assert deliver(a, "A1").json()["delivered"] == 1
    assert state(a, "A1") == ("kitchen", True) and events(app, "partly_served") == 1
    r = a.post(f"/api/v1/kitchen/tickets/{tk['id']}/recall", {"kitchen_id": bar})        # it is drunk already
    assert (r.status_code, r.json()["error"]) == (409, "ticket_served")
    assert ready(a, tk["id"], grill).status_code == 200
    assert state(a, "A1") == ("ready", False)
    assert a.post(f"/api/v1/kitchen/tickets/{tk['id']}/recall").status_code == 200       # only the food comes back
    assert state(a, "A1") == ("kitchen", True)
    assert [ln["ready"] for ln in ticket(a, tk["ticket_no"])["lines"]].count(True) == 1
    assert ready(a, tk["id"], grill).status_code == 200
    assert deliver(a, "A1").json()["delivered"] == 1
    assert state(a, "A1") == ("open", False) and ticket(a, tk["ticket_no"])["status"] == "served"


def test_two_tables_of_one_ticket_are_served_apart(a, app):
    o, tk = sent(a, "A1", [("SAI", 3)])
    assert split(a, o, "A2", [("SAI", 1)]).status_code == 200
    done(a, tk)
    assert deliver(a, "A2").json()["delivered"] == 1
    assert state(a, "A1") == ("ready", False) and state(a, "A2") == ("open", False)
    assert sorted(ln["quantity"] for ln in ticket(a, tk["ticket_no"])["lines"]) == [1, 2]
    assert deliver(a, "A1").json()["delivered"] == 2
    assert state(a, "A1") == ("open", False) and ticket(a, tk["ticket_no"])["status"] == "served"
    assert r11(app)["status"] == "ok", r11(app)


def test_taken_food_stays_taken_when_the_bill_moves_or_merges(a, app):
    o, tk = sent(a, "A1", [("SAI", 1)])
    done(a, tk)
    deliver(a, "A1")
    assert move(a, bill_at(a, "A1"), "A2").status_code == 200
    assert state(a, "A2") == ("open", False)
    o2, second = sent(a, "A1", [("KOHV", 1)])
    assert merge(a, bill_at(a, "A2"), bill_at(a, "A1")).status_code == 200
    assert state(a, "A1") == ("kitchen", True)
    done(a, second)
    assert deliver(a, "A1").json()["delivered"] == 1
    assert r11(app)["status"] == "ok", r11(app)


def test_a_paid_bill_and_another_tenant_are_refused(a, b, app):
    o, tk = sent(a, "A1", [("SAI", 1)])
    done(a, tk)
    assert b.post(f"/api/v1/orders/{o['id']}/delivered").status_code == 404
    a.open_drawer()
    due = bill(a, o["id"])["total_cents"]
    assert pay(a, o["id"], "card", 100, due).status_code == 201
    assert deliver(a, "A1").json()["delivered"] == 1                                     # part-paid guests eat too
    assert pay(a, o["id"], "card", due - 100, due).status_code == 201
    r = a.post(f"/api/v1/orders/{o['id']}/delivered")
    assert (r.status_code, r.json()["error"]) == (409, "order_not_open")


def test_two_waiters_at_once_take_the_food_once(a, app):
    o, tk = sent(a, "A1", [("SAI", 3)])
    done(a, tk)
    url = f"/api/v1/orders/{o['id']}/delivered"
    with ThreadPoolExecutor(4) as pool:
        got = [f.result() for f in [pool.submit(a.post, url) for _ in range(4)]]
    assert [r.status_code for r in got] == [200] * 4 and sorted(r.json()["delivered"] for r in got) == [0, 0, 0, 3]
    with app.state.session_factory() as s:
        d = s.scalars(select(KitchenLineDelivery)).one()
        assert (d.quantity, d.delivered_by) == (3, "kassa1")
        d.quantity = 1
        with pytest.raises(AppendOnlyViolation):
            s.flush()
        s.rollback()
    with app.state.admin_engine.begin() as c:                                            # a row nobody could have made
        c.execute(update(KitchenLineDelivery).values(quantity=4))
    assert "more units taken to a table" in str(r11(app))


def test_when_food_was_ordered_ready_and_taken_stays_what_was_seen(a, app, clock):
    """PRIME 29.12: ordered 12:02, ready 12:10, taken 12:25. A repeated tap at 12:40 and the payment move none of them,
    and food nobody marked as taken has no such moment: it is not guessed from the payment."""
    noon = clock.at.replace(hour=12, minute=0, second=0, microsecond=0)

    def at(minute):
        clock.at = noon + timedelta(minutes=minute)
    a.open_drawer()
    at(2)
    _o, seen = sent(a, "A1", [("SAI", 1)])
    _o2, unseen = sent(a, "A2", [("SAI", 1)])
    at(10)
    done(a, seen)
    done(a, unseen)
    at(25)
    assert deliver(a, "A1").json()["delivered"] == 1
    at(40)
    assert deliver(a, "A1").json()["delivered"] == 0
    assert a.post(f"/api/v1/kitchen/tickets/{seen['id']}/ready").status_code in (200, 409)
    at(50)
    for code in ("A1", "A2"):
        o = bill_at(a, code)
        total = bill(a, o["id"])["remaining_cents"]
        r = pay(a, o["id"], "cash", total, total, tendered_cents=500)
        assert r.status_code in (200, 201), r.text
    with app.state.session_factory() as s:
        def moments(tk):
            row = s.get(KitchenTicket, tk["id"])
            taken = [e.occurred_at for e in s.scalars(select(OutboxEvent).where(OutboxEvent.type == "kitchen.ticket.served",
                                                                               OutboxEvent.aggregate_id == tk["id"]))]
            return [round((x - noon).total_seconds() / 60) for x in (row.created_at, row.ready_at, *taken)]
        assert moments(seen) == [2, 10, 25]                     # 8 minutes in the kitchen, 15 waiting to be taken
        assert moments(unseen) == [2, 10]
        line = s.scalars(select(KitchenLineDelivery)).one()
        assert round((line.created_at - noon).total_seconds() / 60) == 25
