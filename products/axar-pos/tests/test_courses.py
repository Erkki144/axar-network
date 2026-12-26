"""Owner 08.12 ("käigud: hoia / saada"): the waiter takes the whole order, the kitchen gets
the starters now and the main course when the waiter calls it.

A line has a course 1–4 (none = send at once). ``Order.fired_course`` starts at 1; a line of
a later course is HELD: "Saada kööki" leaves it out, "Saada käik N" calls course N and sends
it (and every earlier held course). Once a line has gone to the kitchen its course is fixed.
SQLite and PostgreSQL (RLS).
"""

import uuid

from test_orders import open_order, send, table_id
from test_split_bill import split
from test_table_transfer import merge, r11


def put_lines(api, order, lines):
    """lines: (sku, qty, course)."""
    return api.c.put(f"/api/v1/orders/{order['id']}/lines", headers=api.h, json={
        "version": order["version"],
        "lines": [{"product_id": api.product_id(sku), "quantity": q, "course": c} for sku, q, c in lines]})


def fire(api, order, course):
    return api.post(f"/api/v1/orders/{order['id']}/kitchen", {"version": order["version"], "course": course},
                    headers={"Idempotency-Key": str(uuid.uuid4())})


def by_sku(api, o):
    ids = {api.product_id(s): s for s in ("SAI", "KOHV")}
    return {ids[ln["product_id"]]: ln for ln in o["lines"]}


def test_a_later_course_is_held_until_the_waiter_calls_it(a, app):
    r = put_lines(a, open_order(a, "A1"), [("SAI", 2, None), ("KOHV", 1, 2)])
    assert r.status_code == 200, r.text
    o = r.json()
    assert o["fired_course"] == 1
    ln = by_sku(a, o)
    assert (ln["SAI"]["course"], ln["SAI"]["held"], ln["KOHV"]["course"], ln["KOHV"]["held"]) == (None, False, 2, True)
    r = send(a, o)
    assert r.status_code == 201, r.text
    t1, o = r.json()["ticket"], r.json()["order"]
    assert [(x["quantity"], x["course"]) for x in t1["lines"]] == [(2, None)]          # the main waits
    assert by_sku(a, o)["KOHV"]["sent_quantity"] == 0
    r = send(a, o)                                                                       # nothing else to send
    assert r.status_code == 409 and "Saada käik" in r.json()["message"]
    r = fire(a, o, 2)
    assert r.status_code == 201, r.text
    t2, o = r.json()["ticket"], r.json()["order"]
    assert [(x["quantity"], x["course"]) for x in t2["lines"]] == [(1, 2)]
    assert o["fired_course"] == 2 and not any(x["held"] for x in o["lines"])
    kds = {x["id"]: x for x in a.get("/api/v1/kitchen/tickets").json()}
    assert kds[t2["id"]]["lines"][0]["course"] == 2                                       # the cook sees "K2"
    assert r11(app)["status"] == "ok", r11(app)


def test_calling_course_3_also_sends_a_forgotten_course_2(a):
    o = put_lines(a, open_order(a, "A1"), [("SAI", 1, 2), ("KOHV", 1, 3)]).json()
    assert send(a, o).status_code == 409                                                # everything is held
    r = fire(a, o, 3)
    assert r.status_code == 201, r.text
    assert sorted(x["course"] for x in r.json()["ticket"]["lines"]) == [2, 3]
    assert r.json()["order"]["fired_course"] == 3


def test_items_added_to_a_called_course_go_straight_away(a):
    o = put_lines(a, open_order(a, "A1"), [("SAI", 1, 2)]).json()
    o = fire(a, o, 2).json()["order"]
    o = put_lines(a, o, [("SAI", 1, 2), ("KOHV", 1, 2)]).json()
    assert not by_sku(a, o)["KOHV"]["held"]
    assert [x["course"] for x in send(a, o).json()["ticket"]["lines"]] == [2]


def test_calling_an_empty_or_bad_course_changes_nothing(a):
    o = put_lines(a, open_order(a, "A1"), [("SAI", 1, None), ("KOHV", 1, 2)]).json()
    r = fire(a, o, 3)                                                                    # nothing in course 3
    assert r.status_code == 409 and r.json()["error"] == "nothing_to_send"
    for bad in (1, 5, 0, "2"):
        assert fire(a, o, bad).status_code == 422
    for bad in (0, 5, 1.5):
        assert put_lines(a, o, [("SAI", 1, bad)]).status_code == 422
    again = a.get(f"/api/v1/orders/{o['id']}").json()
    assert (again["version"], again["fired_course"]) == (o["version"], 1)               # no bump, no ticket
    assert a.get("/api/v1/kitchen/tickets").json() == []


def test_a_sent_lines_course_is_locked(a):
    o = put_lines(a, open_order(a, "A1"), [("SAI", 1, None), ("KOHV", 1, 2)]).json()
    o = send(a, o).json()["order"]
    r = put_lines(a, o, [("SAI", 1, 2), ("KOHV", 1, 2)])
    assert r.status_code == 409 and r.json()["error"] == "course_locked"
    r = put_lines(a, o, [("SAI", 2, None), ("KOHV", 1, None)])                           # held line: free to move
    assert r.status_code == 200, r.text
    assert not by_sku(a, r.json())["KOHV"]["held"]


def test_split_carries_the_course_and_merge_keeps_the_further_course(a, app):
    o = put_lines(a, open_order(a, "A1"), [("SAI", 2, None), ("KOHV", 2, 2)]).json()
    o = send(a, o).json()["order"]
    r = split(a, o, "A2", [("KOHV", 1)])
    assert r.status_code == 200, r.text
    new = {t["code"]: t["open_order"] for t in a.get("/api/v1/tables").json()}["A2"]
    new = a.get(f"/api/v1/orders/{new['id']}").json()
    kohv = by_sku(a, new)["KOHV"]
    assert (kohv["course"], kohv["held"]) == (2, True)                                   # still waiting there
    src = a.get(f"/api/v1/orders/{o['id']}").json()
    src = fire(a, src, 2).json()["order"]                                                # A1 calls its main
    r = merge(a, new, src)                                                               # A2 joins A1
    assert r.status_code == 200, r.text
    dst = a.get(f"/api/v1/orders/{src['id']}").json()
    assert dst["fired_course"] == 2 and not by_sku(a, dst)["KOHV"]["held"]
    assert [x["course"] for x in send(a, dst).json()["ticket"]["lines"]] == [2]          # the joined main
    assert r11(app)["status"] == "ok", r11(app)


def test_a_merge_keeps_the_same_item_in_two_courses_apart(a, app):
    """The coffee for now goes to the kitchen; the one for later still waits to be called."""
    o1 = put_lines(a, open_order(a, "A1"), [("KOHV", 1, None)]).json()
    o2 = put_lines(a, open_order(a, "A2"), [("KOHV", 1, 2)]).json()
    r = merge(a, o2, o1)
    assert r.status_code == 200, r.text
    o = r.json()
    assert [(ln["course"], ln["quantity"], ln["held"]) for ln in o["lines"]] == [(None, 1, False), (2, 1, True)]
    r = send(a, o)
    assert r.status_code == 201 and [ln["course"] for ln in r.json()["ticket"]["lines"]] == [None]
    r = fire(a, r.json()["order"], 2)
    assert r.status_code == 201 and [ln["course"] for ln in r.json()["ticket"]["lines"]] == [2]
    assert r11(app)["status"] == "ok", r11(app)


def test_another_tenant_cannot_call_a_course(a, b):
    o = put_lines(a, open_order(a, "A1"), [("KOHV", 1, 2)]).json()
    assert fire(b, o, 2).status_code == 404
    assert a.get(f"/api/v1/orders/{o['id']}").json()["fired_course"] == 1
    assert table_id(a, "A1")
