"""Sold-out marks ("otsas") and open-price products ("vaba summa").

Runs on SQLite and PostgreSQL (RLS).
"""

import json
import uuid

from sqlalchemy import select

from axar_pos import reconcile
from axar_pos.models import AuthEvent, OutboxEvent, Product, Register
from test_event_contracts import validator
from test_payments import bill, open_bill, pay


def add_open_product(app, tenant="t-a", sku="VABA24"):
    with app.state.session_factory() as s:
        p = Product(tenant_id=tenant, sku=sku, name="Vaba summa", price_cents=0, tax_category="standard",
                    category="Muud", kind="open_price")
        s.add(p)
        s.commit()
        return p.id


def catalog(api, register="R1"):
    return {p["sku"]: p for p in api.get("/api/v1/products", params={"register_id": api.register_id(register)}).json()}


def mark(api, sku, sold_out, register="R1"):
    return api.put(f"/api/v1/registers/{api.register_id(register)}/sold-out",
                   {"product_id": api.product_id(sku), "sold_out": sold_out})


def open_line_sale(api, pid, cents, tendered, qty=1, key=None):
    body = {"register_id": api.register_id(), "tendered_cents": tendered,
            "lines": [{"product_id": pid, "quantity": qty, "unit_price_cents": cents}]}
    return api.post("/api/v1/sales/cash", body, headers={"Idempotency-Key": key or str(uuid.uuid4())})


def reconcile_ok(app, tenant="t-a"):
    with app.state.session_factory() as s:
        rep = reconcile.check(s, tenant)
    assert rep["ok"], [c for c in rep["checks"] if c["status"] == "fail"]


# ------------------------------------------------------------------ sold out


def test_sold_out_blocks_new_sales_at_that_place_only_and_is_logged(a, b, app):
    a.open_drawer()
    r = mark(a, "KOHV", True)
    assert r.status_code == 200 and r.json()["sold_out"] is True, r.text
    assert catalog(a)["KOHV"]["sold_out"] is True
    assert catalog(a, "R2")["KOHV"]["sold_out"] is True          # same place, every till sees it
    assert not any(p["sold_out"] for p in catalog(b).values())      # other tenant untouched
    r = a.sell([("KOHV", 1)], 500)
    assert r.status_code == 409 and r.json()["error"] == "sold_out", r.text
    assert a.sell([("SAI", 1)], 500).status_code == 201           # everything else still sells
    assert mark(a, "KOHV", True).json()["sold_out"] is True        # idempotent
    assert mark(a, "KOHV", False).json()["sold_out"] is False
    assert a.sell([("KOHV", 1)], 500).status_code == 201
    with app.state.session_factory() as s:
        events = list(s.scalars(select(AuthEvent.event).where(AuthEvent.event.like("product.%")).order_by(AuthEvent.id)))
    assert events == ["product.sold_out", "product.available"]   # the repeat mark logs nothing
    reconcile_ok(app)


def test_a_mark_tells_the_other_tills_of_that_place_once(a, app):
    """F79: without the event another till shows the product as available until its view is changed."""
    reg, kohv = a.register_id(), a.product_id("KOHV")
    for want in (True, True, False, False):                       # each repeat changes nothing and says nothing
        assert mark(a, "KOHV", want).status_code == 200
    with app.state.session_factory() as s:
        evs = list(s.scalars(select(OutboxEvent).where(OutboxEvent.type == "catalog.availability.changed")
                             .order_by(OutboxEvent.recorded_seq)))
        place = s.scalar(select(Register.location_id).where(Register.id == reg))
        assert [json.loads(e.payload)["sold_out"] for e in evs] == [True, False]
        for e in evs:
            validator("catalog.availability.changed.v1.schema.json").validate(json.loads(e.payload))
        assert {(e.tenant_id, e.location_id, e.aggregate_id) for e in evs} == {
            ("t-a", place, str(kohv))}                # the stream sends it to this place only
    reconcile_ok(app)


def test_sold_out_refuses_more_on_a_bill_but_an_existing_line_stays_payable(a, app):
    a.open_drawer()
    o = open_bill(a, [("KOHV", 1)])
    mark(a, "KOHV", True)
    r = a.c.put(f"/api/v1/orders/{o['id']}/lines", headers=a.h, json={"version": o["version"], "lines": [
        {"product_id": a.product_id("KOHV"), "quantity": 2}]})
    assert r.status_code == 409 and r.json()["error"] == "sold_out"
    assert pay(a, o["id"], "cash", 250, 250, tendered_cents=500).status_code == 201
    assert bill(a, o["id"])["status"] == "paid"


def test_sold_out_mark_is_a_till_action_scoped_to_the_register(a, b):
    r = b.put(f"/api/v1/registers/{a.register_id()}/sold-out", {"product_id": a.product_id("KOHV"), "sold_out": True})
    assert r.status_code == 404
    r = a.put(f"/api/v1/registers/{a.register_id()}/sold-out", {"product_id": 999999, "sold_out": True})
    assert r.status_code == 404


# ---------------------------------------------------------------- open price


def test_open_price_sale_uses_the_typed_amount_and_server_vat(a, app):
    pid = add_open_product(app)
    a.open_drawer()
    p = catalog(a)["VABA24"]
    assert p["open_price"] is True and p["price_cents"] is None and p["open_price_max_cents"] == 20000
    q = a.post("/api/v1/sales/quote", {"register_id": a.register_id(),
                                       "lines": [{"product_id": pid, "quantity": 1, "unit_price_cents": 1240}]})
    assert q.status_code == 200, q.text
    assert q.json()["total_cents"] == 1240 and q.json()["vat_cents"] == 240
    r = open_line_sale(a, pid, 1240, 1300)
    assert r.status_code == 201, r.text
    sale = r.json()
    assert sale["total_cents"] == 1240 and sale["lines"][0]["unit_price_cents"] == 1240
    reconcile_ok(app)


def test_open_price_needs_an_amount_within_the_limit_and_fixed_prices_stay_fixed(a, app):
    pid = add_open_product(app)
    a.open_drawer()
    r = a.post("/api/v1/sales/cash", {"register_id": a.register_id(), "tendered_cents": 1000,
                                      "lines": [{"product_id": pid, "quantity": 1}]},
               headers={"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 422 and r.json()["error"] == "open_price_required"
    r = open_line_sale(a, pid, 20001, 30000)
    assert r.status_code == 422 and r.json()["error"] == "open_price_over_limit"
    r = open_line_sale(a, a.product_id("KOHV"), 1, 500)          # a priced product cannot be re-priced
    assert r.status_code == 422 and r.json()["error"] == "price_not_editable"
    r = open_line_sale(a, pid, 0, 500)
    assert r.status_code == 422                                     # schema: at least 1 cent


def test_the_manager_sets_the_open_price_limit_in_pos_settings(a, app):
    pid = add_open_product(app)
    a.open_drawer()
    m = a.as_role("manager")
    got = m.get("/api/v1/admin/pos-settings").json()
    assert got["open_price_max_cents"] == 20000
    r = m.put("/api/v1/admin/pos-settings", {"offline_limit_hours": 72, "open_price_max_cents": 50000})
    assert r.status_code == 200 and r.json()["open_price_max_cents"] == 50000, r.text
    assert open_line_sale(a, pid, 45000, 45000).status_code == 201
    assert catalog(a)["VABA24"]["open_price_max_cents"] == 50000
    with app.state.session_factory() as s:
        detail = s.scalar(select(AuthEvent.detail).where(AuthEvent.event == "pos_settings.changed"))
    assert "open_price_max_cents" in detail


def test_open_price_on_a_bill_and_replay_with_the_same_key(a, app):
    pid = add_open_product(app)
    a.open_drawer()
    o = a.post(f"/api/v1/registers/{a.register_id()}/express-order").json()
    r = a.c.put(f"/api/v1/orders/{o['id']}/lines", headers=a.h, json={"version": o["version"], "lines": [
        {"product_id": pid, "quantity": 1, "unit_price_cents": 990},
        {"product_id": a.product_id("KOHV"), "quantity": 1}]})
    assert r.status_code == 200, r.text
    o = r.json()
    assert {ln["product_id"]: ln["unit_price_cents"] for ln in o["lines"]}[pid] == 990
    assert bill(a, o["id"])["total_cents"] == 990 + 250
    assert pay(a, o["id"], "card", 1240, 1240).status_code == 201
    # cash express sale replay: same key + same body = same sale; a different amount = conflict
    key = str(uuid.uuid4())
    first = open_line_sale(a, pid, 500, 500, key=key)
    assert first.status_code == 201
    again = open_line_sale(a, pid, 500, 500, key=key)
    assert again.status_code == 200 and again.json()["id"] == first.json()["id"]
    assert open_line_sale(a, pid, 600, 600, key=key).status_code == 409
    reconcile_ok(app)


def test_a_sold_product_cannot_switch_to_or_from_open_price(a, app):
    a.open_drawer()
    a.sell([("KOHV", 1)], 500)
    m = a.as_role("manager")
    p = m.get(f"/api/v1/catalog/products/{a.product_id('KOHV')}").json()
    r = m.put(f"/api/v1/catalog/products/{p['id']}", {"version": p["version"], "kind": "open_price"})
    assert r.status_code == 409, r.text


def test_office_creates_an_open_price_product_that_sells_without_a_price_approval(a, app):
    m = a.as_role("owner")
    r = m.post("/api/v1/catalog/products", {"sku": "MUU9", "name": "Muu kaup 9%", "base_price_cents": 0,
                                            "tax_category": "reduced", "kind": "open_price"})
    assert r.status_code == 201, r.text
    assert r.json()["price_draft"] is None
    pid = r.json()["product"]["id"]
    a.open_drawer()
    assert catalog(a)["MUU9"]["open_price"] is True
    sale = open_line_sale(a, pid, 1090, 1100)
    assert sale.status_code == 201, sale.text
    assert sale.json()["lines"][0]["vat_rate_bp"] == 900
    reconcile_ok(app)
