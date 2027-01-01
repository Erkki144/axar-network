"""Eat in or takeaway (owner 29.12): a counter sale says that the customer takes it along. The cook, the receipt and
the sales report show it; price and VAT stay as they are. Kohv 2,50 and Saiake 1,99. SQLite and PostgreSQL (RLS)."""

import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select
from test_auth import open_drawer, settings as real_settings, shop, world  # noqa: F401 - fixtures
from test_bill_same_item_twice import ok
from test_edge_setup import central, make_till, till  # noqa: F401 - fixtures
from test_orders import open_order
from test_payments import pay
from test_sales_report import sheet, split
from test_till_bills import deliver, failed_checks, kati, reg, tender, waiting  # noqa: F401 - fixtures

from axar_pos.models import DeviceInbox, Order, Product, Sale

DAY = "2026-03-10"


@pytest.fixture
def settings(request, clock, database_urls):
    from axar_pos.config import Settings
    if "shop" in request.fixturenames:
        return real_settings.__wrapped__(clock, database_urls)
    return Settings(database_url=database_urls[0], admin_database_url=database_urls[1], demo_identity=True, clock=clock)


def sell(a, key=None, **kw):
    return a.post("/api/v1/sales/cash", {"register_id": a.register_id(), "tendered_cents": 1000, "lines": [
        {"product_id": a.product_id("KOHV"), "quantity": 1}], **kw}, headers={"Idempotency-Key": key or str(uuid.uuid4())})


def tickets(a):
    return [(t["away"], [ln["name"] for ln in t["lines"]]) for t in ok(a.get("/api/v1/kitchen/tickets"))]


def report(a):
    return ok(a.as_role("manager").get("/api/v1/admin/sales-report", params={"date_from": DAY, "date_to": DAY}))


def made_at_the_bar(a, app):
    with app.state.session_factory.begin() as s:
        s.scalar(select(Product).where(Product.tenant_id == "t-a", Product.sku == "KOHV")).prep_station = "bar"


def test_a_cash_sale_taken_along_is_said_to_the_cook_on_the_receipt_and_in_the_report(a, app):
    made_at_the_bar(a, app)
    a.open_drawer()
    here, away = ok(sell(a), 201), ok(sell(a, away=True), 201)
    assert (here["away"], away["away"]) == (False, True)
    assert (here["total_cents"], here["vat_cents"]) == (away["total_cents"], away["vat_cents"])
    assert sorted(x for x, _ in tickets(a)) == [False, True]
    paper = [a.get(f"/api/v1/sales/{x['id']}/receipt.txt").text for x in (here, away)]
    assert ["KAASA" in p.splitlines() for p in paper] == [False, True]
    assert split(report(a), "dining") == [("Kohapeal", 250), ("Kaasa", 250)]
    ok(a.as_role("manager").refund(away["id"], [(1, 1)]), 201)               # given back: off the same row
    rep = report(a)
    assert split(rep, "dining") == [("Kohapeal", 250), ("Kaasa", 0)]
    assert sum(x["net_cents"] for x in rep["by_dining"]) == rep["totals"]["net_cents"]
    rows = sheet(a.as_role("manager"), DAY, by="dining")
    assert [(r["Kohapeal või kaasa"], r["Kokku €"]) for r in rows] == [("Kohapeal", "2,50"), ("Kaasa", "0,00"), ("KOKKU", "2,50")]


def test_the_same_key_never_turns_a_sale_into_the_other_kind(a):
    a.open_drawer()
    first = ok(sell(a, "key-away-1", away=True), 201)
    assert ok(sell(a, "key-away-1", away=True))["id"] == first["id"]
    assert sell(a, "key-away-1").status_code == 409
    assert sell(a, away="jah").status_code == 422


def test_a_card_sale_carries_it_and_the_next_customer_starts_anew(a, app):
    made_at_the_bar(a, app)
    a.open_drawer()

    def lines(o, **kw):
        return ok(a.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "lines": [
            {"product_id": a.product_id("KOHV"), "quantity": 1}], **kw}))

    o = ok(a.post(f"/api/v1/registers/{a.register_id()}/express-order"))
    o = lines(o, away=True)
    assert o["away"] is True and lines(o)["away"] is False                     # changed before paying
    o = lines(ok(a.get(f"/api/v1/orders/{o['id']}")), away=True)
    paid = ok(pay(a, o["id"], "card", 250, 250), 201)
    assert ok(a.get(f"/api/v1/sales/{paid['bill']['sale_id']}"))["away"] is True
    assert [x for x, _ in tickets(a)] == [True]
    assert ok(a.post(f"/api/v1/registers/{a.register_id()}/express-order"))["away"] is False


def test_a_table_is_never_taken_along(a):
    o = open_order(a)
    r = a.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "away": True, "lines": [
        {"product_id": a.product_id("KOHV"), "quantity": 1}]})
    assert r.status_code == 422
    assert ok(a.get(f"/api/v1/orders/{o['id']}"))["lines"] == []


def test_a_till_without_the_centre_sends_it_with_the_sale(shop, till, kati):
    open_drawer(kati, reg(till), 1_000)
    till.up = False
    coffee = next(p.id for p in till.rows(Product) if p.sku == "KOHV")
    row = [{"product_id": coffee, "quantity": 1}]
    r = kati.post("/api/v1/sales/cash", {"register_id": reg(till), "tendered_cents": 250, "away": True, "lines": row},
                  {"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text
    o = kati.post(f"/api/v1/registers/{reg(till)}/express-order").json()
    ok(kati.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "away": True, "lines": row}))
    tender(kati, till, o["id"], "card", 250, 250)
    shop["w"].clock.at += timedelta(hours=1)
    till.up = True
    assert deliver(till) == ["acked"] * 3 and waiting(shop) == []
    assert sorted((s.payment_method, s.away) for s in central(shop, Sale)) == [("card", True), ("cash", True)]
    assert [o.away for o in central(shop, Order)] == [True]
    assert all(json.loads(x.payload).get("away") is True for x in central(shop, DeviceInbox) if x.entry_type == "sale")
    assert failed_checks(shop) == []
