"""How many sat at the tables and what one of them spent, in the sales report (after the owner's guest count, 30.12).
Counting is up to the waiter, so the number must say what it stands on; one company counts once however it paid.
Kohv 2,50, Saiake 1,99; a dinner is 11,48. SQLite and PostgreSQL (RLS)."""

from datetime import timedelta

import pytest
from test_bill_same_item_twice import ok
from test_bills_of_a_table import dinner, get, merge, part, table
from test_orders import open_order, set_lines, table_id
from test_payments import bill, pay
from test_sales_report import DAY, NEXT, report
from test_table_guests import count, text


def seen(a, first=DAY, last=None, **extra):
    g = report(a.as_role("manager"), first, last, **extra)["guests"]
    return g["guests"], g["counted_tables"], g["tables"], g["counted_sales_cents"], g["per_guest_cents"]


def card(a, oid):
    left = bill(a, oid)["remaining_cents"]
    return ok(pay(a, oid, "card", left, bill(a, oid)["total_cents"]), 201)


def test_only_counted_tables_share_the_money_and_a_counter_sale_is_no_table(a, b):
    a.open_drawer()
    assert seen(a) == (0, 0, 0, 0, None)
    card(a, ok(count(a, dinner(a), 4))["id"])
    card(a, dinner(a, "A2")["id"])                                             # nobody counted there
    assert a.sell([("KOHV", 2)], 5000).status_code == 201
    assert seen(a) == (4, 1, 2, 1148, 287)
    assert report(a.as_role("manager"))["totals"]["net_cents"] == 2 * 1148 + 500
    assert seen(a, NEXT) == (0, 0, 0, 0, None) == seen(b)


@pytest.mark.parametrize("own_first", [True, False])
def test_a_company_that_pays_apart_counts_once_in_either_order(a, clock, own_first):
    a.open_drawer()
    o = ok(count(a, dinner(a), 3))
    guest = ok(part(a, o, [("KOHV", 1)]))["split_to"]
    one, two = (o["id"], guest) if own_first else (guest, o["id"])
    card(a, one)
    assert seen(a) == (0, 0, 0, 0, None)                                       # they still sit there
    left = get(a, two)
    assert (left["guests"], table(a)["guests"], bill(a, two)["guests"]) == (3, 3, 3)
    assert bill(a, two)["each_cents"] is None and "igaüks" not in text(a, left)     # one has paid: not a third each
    clock.at += timedelta(minutes=5)
    card(a, two)
    assert seen(a) == (3, 1, 1, 1148, 383)


def test_every_guest_pays_apart_until_the_tables_own_bill_is_empty(a, clock):
    a.open_drawer()
    o = ok(count(a, ok(set_lines(a, open_order(a), [("KOHV", 2)])), 2))
    first = ok(part(a, o, [("KOHV", 1)]))["split_to"]
    card(a, o["id"])
    clock.at += timedelta(minutes=1)
    third = ok(set_lines(a, get(a, first), [("KOHV", 3)]))                     # it stays and is split again
    second = ok(part(a, third, [("KOHV", 1)]))["split_to"]
    card(a, first)
    card(a, second)
    assert seen(a) == (2, 1, 1, 1000, 500)


def test_the_last_count_holds_when_some_have_left(a, clock):
    a.open_drawer()
    o = ok(count(a, dinner(a), 40))                                            # a slip of the finger
    guest = ok(part(a, o, [("KOHV", 1)]))["split_to"]
    card(a, o["id"])
    clock.at += timedelta(minutes=1)
    ok(count(a, get(a, guest), 4))
    card(a, guest)
    assert seen(a) == (4, 1, 1, 1148, 287)


def test_two_tables_put_together_are_one_company(a):
    a.open_drawer()
    one, two = ok(count(a, dinner(a), 2)), ok(count(a, ok(set_lines(a, open_order(a, "A2"), [("SAI", 1)])), 3))
    card(a, ok(merge(a, one, two))["id"])
    assert seen(a) == (5, 1, 1, 1347, 269)


def test_the_rest_of_a_table_joins_another_one_and_nobody_is_counted_twice(a, clock):
    a.open_drawer()
    o = ok(count(a, dinner(a), 3))
    guest = ok(part(a, o, [("KOHV", 1)]))["split_to"]
    card(a, o["id"])
    clock.at += timedelta(minutes=1)
    two = ok(count(a, ok(set_lines(a, open_order(a, "A2"), [("SAI", 1)])), 2))
    both = ok(merge(a, get(a, guest), two))
    assert both["guests"] == 5
    clock.at += timedelta(minutes=1)
    card(a, both["id"])
    assert seen(a) == (5, 1, 1, 1347, 269)


def test_a_guest_who_moves_to_another_table_alone_is_a_table_of_its_own(a):
    a.open_drawer()
    o = ok(count(a, dinner(a), 3))
    guest = get(a, ok(part(a, o, [("KOHV", 1)]))["split_to"])
    ok(a.post(f"/api/v1/orders/{guest['id']}/move", {"version": guest["version"], "table_id": table_id(a, "A2")}))
    assert get(a, guest["id"])["guests"] is None
    card(a, guest["id"])
    card(a, o["id"])
    assert seen(a) == (3, 1, 2, 898, 299)


def test_a_company_that_pays_over_midnight_counts_on_its_first_day_only(a, clock):
    a.open_drawer()
    o = ok(count(a, dinner(a), 2))
    guest = ok(part(a, o, [("KOHV", 1)]))["split_to"]
    card(a, guest)
    clock.at += timedelta(days=1)
    card(a, o["id"])
    assert (seen(a), seen(a, NEXT), seen(a, DAY, NEXT)) == ((2, 1, 1, 1148, 574), (0, 0, 0, 0, None), (2, 1, 1, 1148, 574))


def test_one_place_at_a_time(a, app):
    from axar_pos.models import Location
    a.open_drawer()
    card(a, ok(count(a, dinner(a), 4))["id"])
    with app.state.session_factory.begin() as s:
        here = s.query(Location).filter_by(tenant_id="t-a", code="L1").one().id
        s.add(Location(tenant_id="t-a", code="L2", name="Rannakohvik"))
        s.flush()
        there = s.query(Location).filter_by(tenant_id="t-a", code="L2").one().id
    assert seen(a, location_id=here)[0] == 4 and seen(a, location_id=there) == (0, 0, 0, 0, None)
