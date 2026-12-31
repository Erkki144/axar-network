"""Guests at a table (owner 30.12, after Odoo): counted on the table's bill, seen by the kitchen, and an even share
starts from it. No sum depends on it. Kohv 2,50, Saiake 1,99. SQLite and PostgreSQL (RLS)."""

import concurrent.futures

import pytest
from sqlalchemy import select
from test_bill_same_item_twice import ok
from test_bills_of_a_table import dinner, get, merge, part, table
from test_orders import open_order, send, set_lines, table_id
from test_payments import bill, pay

from axar_pos.models import OutboxEvent


def count(a, o, n):
    return a.c.put(f"/api/v1/orders/{o['id']}/guests", headers=a.h, json={"version": o["version"], "guests": n})


def text(a, o):
    return a.get(f"/api/v1/orders/{o['id']}/bill.txt").text


def test_the_table_the_kitchen_and_the_bill_say_how_many(a, app):
    a.open_drawer()
    o = ok(count(a, open_order(a), 4))
    assert o["guests"] == 4 and table(a)["guests"] == 4                              # counted before anything is ordered
    o = ok(send(a, ok(set_lines(a, o, [("KOHV", 3), ("SAI", 2)]))), 201)["order"]    # 11,48
    assert o["guests"] == 4
    assert [t["guests"] for t in a.get("/api/v1/kitchen/tickets").json()] == [4]
    b = bill(a, o["id"])
    assert (b["guests"], b["each_cents"], b["remaining_cents"]) == (4, 287, 1148)
    assert "4 külalist, igaüks" in text(a, o) and "2,87" in text(a, o)
    o = ok(count(a, o, 3))
    assert bill(a, o["id"])["each_cents"] == 383                                     # 3,8266… up to a whole cent
    o = ok(count(a, o, None))
    assert (o["guests"], bill(a, o["id"])["each_cents"]) == (None, None) and "külalist" not in text(a, o)
    with app.state.session_factory() as s:
        last = max(s.scalars(select(OutboxEvent).where(OutboxEvent.aggregate_id == o["id"])), key=lambda e: e.aggregate_version)
        assert (last.type, last.aggregate_version) == ("order.changed", o["version"])


def test_one_guest_or_a_part_payment_shows_no_share(a):
    a.open_drawer()
    o = ok(count(a, dinner(a), 1))
    assert bill(a, o["id"])["each_cents"] is None
    o = ok(count(a, o, 2))
    assert bill(a, o["id"])["each_cents"] == 574
    ok(pay(a, o["id"], "card", 574, 1148), 201)
    assert bill(a, o["id"])["each_cents"] is None and "igaüks" not in text(a, o)
    refused = count(a, get(a, o["id"]), 3)
    assert (refused.status_code, refused.json()["error"]) == (409, "order_not_open")
    assert get(a, o["id"])["guests"] == 2


@pytest.mark.parametrize("bad", [0, -1, 201, 2.5, "4", True])
def test_only_a_whole_number_of_people(a, bad):
    o = open_order(a)
    assert count(a, o, bad).status_code == 422
    assert get(a, o["id"])["guests"] is None


def test_a_guests_own_bill_shows_the_tables_number_and_cannot_change_it(a):
    o = ok(count(a, dinner(a), 4))
    left = ok(part(a, o, [("KOHV", 1)]))
    mine = get(a, left["split_to"])
    assert (left["guests"], mine["guests"], table(a)["guests"]) == (4, 4, 4)
    assert count(a, mine, 2).status_code == 422
    assert bill(a, o["id"])["each_cents"] is None                                    # somebody already pays apart
    assert bill(a, mine["id"])["each_cents"] is None
    back = ok(merge(a, mine, left))
    assert (back["guests"], bill(a, o["id"])["each_cents"]) == (4, 287)


@pytest.mark.parametrize(("first", "second", "together"), [(2, 3, 5), (2, None, None), (None, 3, None), (None, None, None)])
def test_two_tables_put_together(a, first, second, together):
    one, two = (ok(set_lines(a, open_order(a, code), [("KOHV", 1)])) for code in ("A1", "A2"))
    one, two = (ok(count(a, o, n)) if n else o for o, n in ((one, first), (two, second)))
    assert ok(merge(a, one, two))["guests"] == together


def test_the_number_moves_with_the_bill_and_the_next_guests_start_uncounted(a):
    a.open_drawer()
    o = ok(count(a, dinner(a), 4))
    ok(a.post(f"/api/v1/orders/{o['id']}/move", {"version": o["version"], "table_id": table_id(a, "A2")}))
    assert table(a, "A2")["guests"] == 4 and table(a) is None
    ok(pay(a, o["id"], "card", 1148, 1148), 201)
    assert open_order(a, "A2")["guests"] is None


def test_the_kitchen_follows_a_merged_bill(a):
    one, two = ok(count(a, dinner(a), 2)), ok(count(a, ok(set_lines(a, open_order(a, "A2"), [("SAI", 1)])), 3))
    ok(merge(a, one, two))
    assert [t["guests"] for t in a.get("/api/v1/kitchen/tickets").json()] == [5]


def test_two_waiters_count_at_once_and_one_is_told(a):
    o = open_order(a)
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        codes = sorted(r.status_code for r in pool.map(lambda n: count(a, o, n), (3, 5)))
    assert codes in ([200, 409], [200, 503])
    assert get(a, o["id"])["guests"] in (3, 5)


def test_a_stranger_cannot_count_guests(a, b):
    o = open_order(a)
    assert count(b, o, 3).status_code == 404 and get(a, o["id"])["guests"] is None
