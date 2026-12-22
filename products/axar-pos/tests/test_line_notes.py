"""Owner 07.12: the till passes a short note with an item to the kitchen ("ilma sibulata").

Table: the note rides on the order line and goes out on the ticket; once the kitchen has
the item its note is locked (the kitchen would never see a change). Counter: the note rides
on the sale line and reaches the counter ticket. The note never changes a price.
Runs on SQLite and PostgreSQL (RLS).
"""

import uuid

from test_orders import open_order, send


def put_lines(api, order, lines):
    """lines: (sku, qty, note | None)"""
    return api.c.put(f"/api/v1/orders/{order['id']}/lines", headers=api.h, json={
        "version": order["version"],
        "lines": [{"product_id": api.product_id(sku), "quantity": q, **({"note": n} if n is not None else {})}
                  for sku, q, n in lines]})


def test_a_table_note_goes_to_the_kitchen_with_the_item(a):
    r = put_lines(a, open_order(a), [("SAI", 2, "ilma sibulata"), ("KOHV", 1, None)])
    assert r.status_code == 200, r.text
    o = r.json()
    assert {ln["product_id"]: ln["note"] for ln in o["lines"]} == {a.product_id("SAI"): "ilma sibulata",
                                                                  a.product_id("KOHV"): None}
    t = send(a, o)
    assert t.status_code == 201, t.text
    notes = {ln["name"]: ln["note"] for ln in t.json()["ticket"]["lines"]}
    assert notes["Saiake"] == "ilma sibulata" and notes["Kohv"] is None


def test_the_note_of_an_item_the_kitchen_has_is_locked_but_more_of_it_can_be_added(a):
    o = put_lines(a, open_order(a), [("SAI", 1, "gluteenivaba")]).json()
    o = send(a, o).json()["order"]
    r = put_lines(a, o, [("SAI", 1, "hoopis tavaline")])
    assert r.status_code == 409 and r.json()["error"] == "note_locked"
    r = put_lines(a, o, [("SAI", 1, None)])                      # removing it is a change too
    assert r.status_code == 409 and r.json()["error"] == "note_locked"
    r = put_lines(a, o, [("SAI", 2, "gluteenivaba")])            # same note, one more
    assert r.status_code == 200, r.text
    t = send(a, r.json()).json()["ticket"]
    assert [(ln["quantity"], ln["note"]) for ln in t["lines"]] == [(1, "gluteenivaba")]


def test_an_unsent_note_can_still_change(a):
    o = put_lines(a, open_order(a), [("SAI", 1, "vähem soola")]).json()
    r = put_lines(a, o, [("SAI", 1, "ilma soolata")])
    assert r.status_code == 200 and r.json()["lines"][0]["note"] == "ilma soolata"


def test_bad_notes_are_refused(a):
    o = open_order(a)
    for bad in ["", "   ", "x" * 141, "rida\nteine", "tab\there"]:
        r = put_lines(a, o, [("SAI", 1, bad)])
        assert r.status_code == 422, (bad, r.text)


def test_a_counter_note_reaches_the_counter_ticket_and_never_changes_the_price(a):
    a.open_drawer()
    body = a.sale_body([("SAI", 1)], 500)
    plain = a.post("/api/v1/sales/quote", {"lines": body["lines"]}).json()
    body["lines"][0]["note"] = "kaasa"
    noted = a.post("/api/v1/sales/quote", {"lines": body["lines"]}).json()
    assert noted["total_cents"] == plain["total_cents"]
    r = a.post("/api/v1/sales/cash", body, headers={"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text
    t = a.post(f"/api/v1/sales/{r.json()['id']}/kitchen")      # #68: written with the sale, replayed here
    assert t.status_code == 200, t.text
    assert t.json()["ticket"]["lines"][0]["note"] == "kaasa"


def test_the_same_key_with_a_different_note_is_a_different_request(a):
    """The note is part of the sale request: a retry must be byte-for-byte the same."""
    a.open_drawer()
    key = str(uuid.uuid4())
    body = a.sale_body([("SAI", 1)], 500)
    body["lines"][0]["note"] = "kaasa"
    assert a.post("/api/v1/sales/cash", body, headers={"Idempotency-Key": key}).status_code == 201
    body["lines"][0]["note"] = "kohapeal"
    r = a.post("/api/v1/sales/cash", body, headers={"Idempotency-Key": key})
    assert r.status_code in (409, 422), r.text


def test_old_requests_without_notes_keep_their_idempotency(a):
    """Old clients (no note field) replay exactly as before."""
    a.open_drawer()
    key = str(uuid.uuid4())
    first = a.sell([("SAI", 1)], 500, key=key)
    again = a.sell([("SAI", 1)], 500, key=key)
    assert first.status_code == 201 and again.status_code == 200
    assert again.json()["id"] == first.json()["id"]
