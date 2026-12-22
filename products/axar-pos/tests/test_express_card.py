"""Day simulation S1: card (and split) payment in the EXPRESS sale.

Each register gets one hidden express table on first use; the express card
payment runs through the same bill flow as a table bill. Runs on SQLite and
PostgreSQL (RLS).
"""

import uuid

from axar_pos import reconcile
from test_payments import bill, pay


def express(api, register="R1"):
    r = api.post(f"/api/v1/registers/{api.register_id(register)}/express-order")
    assert r.status_code == 200, r.text
    return r.json()


def set_lines(api, o, lines):
    r = api.c.put(f"/api/v1/orders/{o['id']}/lines", headers=api.h, json={"version": o["version"], "lines": [
        {"product_id": api.product_id(sku), "quantity": q} for sku, q in lines]})
    assert r.status_code == 200, r.text
    return r.json()


def test_express_card_sale_is_one_receipt_and_the_table_is_never_listed(a, app):
    a.open_drawer()
    tables_before = a.get("/api/v1/tables").json()
    o = set_lines(a, express(a), [("KOHV", 2)])
    assert express(a)["id"] == o["id"]                                   # same open order while unpaid
    r = pay(a, o["id"], "card", 500, 500)
    assert r.status_code == 201, r.text
    sale_id = r.json()["bill"]["sale_id"]
    sale = a.get(f"/api/v1/sales/{sale_id}").json()
    assert (sale["payment_method"], sale["total_cents"]) == ("card", 500)
    assert a.get("/api/v1/tables").json() == tables_before                # never a table in the room
    nxt = express(a)
    assert nxt["id"] != o["id"] and nxt["lines"] == []                    # next customer: a fresh order
    with app.state.session_factory() as s:
        rep = reconcile.check(s, "t-a")
    assert not [c for c in rep["checks"] if c["status"] == "fail"], rep


def test_declined_card_keeps_the_express_order_for_the_retry(a):
    a.open_drawer()
    o = set_lines(a, express(a), [("KOHV", 1)])
    r = pay(a, o["id"], "card", 250, 250, simulate="declined")
    assert r.json()["payment"]["status"] == "declined"
    assert express(a)["id"] == o["id"]
    assert pay(a, o["id"], "cash", 250, 250, tendered_cents=500).status_code == 201   # customer pays cash instead
    assert bill(a, o["id"])["status"] == "paid"


def test_each_register_has_its_own_express_order_and_tenants_are_separate(a, b):
    a.open_drawer(register="R1")
    o1, o2 = express(a, "R1"), express(a, "R2")
    assert o1["id"] != o2["id"] and o1["table_id"] != o2["table_id"]
    assert b.get(f"/api/v1/orders/{o1['id']}").status_code == 404
    r = b.post(f"/api/v1/registers/{a.register_id('R1')}/express-order")
    assert r.status_code == 404
    assert str(uuid.UUID(o1["id"]))
