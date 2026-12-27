"""F63: a table opened by mistake is freed; a bill with goods or money is never closed this way."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from axar_pos.models import Order, OrderVoid, Payment
from test_order_void import void
from test_orders import open_order, send, set_lines
from test_payments import pay
from test_table_transfer import r11


def release(api, order, version=None):
    return api.post(f"/api/v1/orders/{order['id']}/release", {"version": version or order["version"]})


def table(api, order):
    return next(t for t in api.get("/api/v1/tables").json() if t["id"] == order["table_id"])


def test_an_empty_bill_is_closed_and_the_table_gets_a_new_one(a, app):
    o = open_order(a, "A1")
    r = release(a, o)
    assert (r.status_code, r.json()["status"]) == (200, "voided"), r.text
    assert table(a, o)["open_order"] is None
    again = release(a, o)
    assert (again.status_code, again.json()["error"]) == (409, "order_not_open")
    assert open_order(a, "A1")["id"] != o["id"]
    assert r11(app)["status"] == "ok"


def test_a_bill_with_goods_or_an_old_version_stays_open(a):
    o = open_order(a, "A1")
    new = set_lines(a, o, [("KOHV", 1)]).json()
    stale = release(a, o)
    assert (stale.status_code, stale.json()["error"]) == (409, "order_changed")
    assert release(a, new).status_code == 422
    left = table(a, o)["open_order"]
    assert (left["id"], left["item_count"], left["version"]) == (o["id"], 1, new["version"])


def test_a_fully_voided_bill_is_closed_and_its_void_record_stays(a, app):
    o = open_order(a, "A1")
    o = set_lines(a, o, [("SAI", 1)]).json()
    assert send(a, o).status_code in (200, 201)
    o = a.get(f"/api/v1/orders/{o['id']}").json()
    assert void(a, o, a.product_id("SAI")).status_code in (200, 201)
    o = a.get(f"/api/v1/orders/{o['id']}").json()
    assert o["lines"] == [] and release(a, o).status_code == 200
    with app.state.session_factory() as s:
        assert s.scalar(select(OrderVoid).where(OrderVoid.order_id == o["id"])) is not None
    assert r11(app)["status"] == "ok"


@pytest.mark.parametrize("status, code", [("pending", 422), ("unknown", 422), ("captured", 422), ("declined", 200)])
def test_money_on_the_bill_keeps_it_open(a, app, status, code):
    paid = set_lines(a, open_order(a, "A2"), [("KOHV", 2)]).json()
    assert pay(a, paid["id"], "card", 100, 500).status_code in (200, 201)
    o = open_order(a, "A1")
    with app.state.session_factory() as s:   # the money of another bill put on this empty one
        p = s.scalar(select(Payment).where(Payment.order_id == paid["id"]))
        p.order_id, p.status = o["id"], status
        s.commit()
    assert release(a, o).status_code == code
    with app.state.session_factory() as s:
        assert s.get(Order, o["id"]).status == ("voided" if code == 200 else "open")


def test_another_tenant_cannot_free_the_table(a, b):
    o = open_order(a, "A1")
    assert release(b, o).status_code == 404
    assert table(a, o)["open_order"]["id"] == o["id"]
