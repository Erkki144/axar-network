"""Owner 30.12: „kas avatud arved on ka olemas?“ - every bill that is open now, with what it still owes, in one list.

The sum of each row is compared with the bill itself. SQLite and PostgreSQL (RLS)."""

from datetime import timedelta

from axar_pos import payments, services
from test_payments import bill, open_bill, pay, table_id

HERE, OFFICE = "/api/v1/open-bills", "/api/v1/admin/open-bills"


def test_every_row_owes_what_its_bill_owes(a, b, clock):
    one = open_bill(a, [("SAI", 2), ("KOHV", 1)])
    clock.at += timedelta(minutes=1)
    two = open_bill(a, [("KOHV", 3)], "A2")
    total = bill(a, one["id"])["total_cents"]
    a.post("/api/v1/drawer/open", {"register_id": a.register_id("R1"), "opening_float_cents": 5000})
    assert pay(a, one["id"], "card", 100, total).status_code in (200, 201)
    got = a.get(HERE).json()
    assert [r["order_id"] for r in got["bills"]] == [one["id"], two["id"]] and got["count"] == 2      # oldest first
    for r in got["bills"]:
        x = bill(a, r["order_id"])
        assert (r["total_cents"], r["paid_cents"], r["remaining_cents"]) == (x["total_cents"], x["paid_cents"], x["remaining_cents"])
        assert r["waiting_cents"] == x["pending_transfer_cents"] + x["in_flight_cents"]
    assert got["bills"][0]["paid_cents"] == 100 and got["remaining_cents"] == sum(r["remaining_cents"] for r in got["bills"])
    assert [(x["quantity"]) for x in got["bills"][0]["lines"]] == [2, 1] and got["bills"][0]["lines"][0]["name"]
    assert a.get(OFFICE).json() == got
    today = a.get("/api/v1/admin/today").json()
    assert today["open_bills"] == {"count": 2, "remaining_cents": got["remaining_cents"], "unknown": 0} and today["waiting"]["old_bills"] == 0
    assert b.get(HERE).json()["bills"] == [] == b.get(OFFICE).json()["bills"]                          # another company


def test_a_table_only_looked_at_and_a_paid_bill_are_not_open(a):
    a.post(f"/api/v1/tables/{table_id(a, 'A2')}/order")
    assert a.get(HERE).json() == {"bills": [], "count": 0, "remaining_cents": 0, "unknown": 0, "old": 0}
    o = open_bill(a, [("KOHV", 1)])
    a.post("/api/v1/drawer/open", {"register_id": a.register_id("R1"), "opening_float_cents": 5000})
    due = bill(a, o["id"])["remaining_cents"]
    assert a.get(HERE).json()["remaining_cents"] == due
    assert pay(a, o["id"], "card", due, due).status_code in (200, 201)
    assert a.get(HERE).json()["count"] == 0 == a.get(OFFICE).json()["count"]


def test_a_bill_left_from_the_day_before_waits_for_the_manager(a, clock):
    open_bill(a, [("KOHV", 1)])
    clock.at += timedelta(days=1)
    got = a.get(OFFICE).json()
    assert got["old"] == 1 and got["bills"][0]["old"] and got["bills"][0]["business_date"] == "2026-03-10"
    assert a.get("/api/v1/admin/today").json()["waiting"]["old_bills"] == 1


def test_a_bill_without_a_price_does_not_hide_the_others(a, clock, monkeypatch):
    bad = open_bill(a, [("KOHV", 1)])
    clock.at += timedelta(minutes=1)
    good = open_bill(a, [("SAI", 1)], "A2")
    real = payments.bill_state

    def state(s, tenant, order, *x):
        if order.id == bad["id"]:
            raise services.TaxRateMissing("no rate")
        return real(s, tenant, order, *x)
    monkeypatch.setattr(payments, "bill_state", state)
    got = a.get(OFFICE).json()
    assert [r["remaining_cents"] is None for r in got["bills"]] == [True, False] and got["unknown"] == 1
    assert got["bills"][1]["order_id"] == good["id"] and got["remaining_cents"] == got["bills"][1]["remaining_cents"]


def test_an_unfinished_counter_sale_is_in_the_office_and_not_at_the_till(a):
    o = a.post(f"/api/v1/registers/{a.register_id('R1')}/express-order").json()
    r = a.c.put(f"/api/v1/orders/{o['id']}/lines", headers=a.h, json={
        "version": o["version"], "lines": [{"product_id": a.product_id("KOHV"), "quantity": 1}]})
    assert r.status_code == 200, r.text
    assert a.get(HERE).json()["count"] == 0
    assert [x["counter"] for x in a.get(OFFICE).json()["bills"]] == [True]
