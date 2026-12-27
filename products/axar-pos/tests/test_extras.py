"""Paid extras (ROADMAP_ONE 1.5): "+ Kaerapiim 0,50" belongs to its item on the bill and in the kitchen, and is a sale line
of its own on the receipt. The way from an offline till to the centre: ``test_till_bills``. SQLite and PostgreSQL."""

import uuid
from datetime import timedelta

import pytest
from test_catalog_pricing import JAAN, MARI, approve, mgr, propose, recon, till
from test_orders import open_order, send
from test_payments import bill, pay
from test_product_variants import make_oat_latte


def new_extra(a, name="Kaerapiim", cents=50, sku="KOHV", ok=True):
    r = mgr(a, MARI).post(f"/api/v1/catalog/products/{a.product_id(sku)}/extras", {"name": name, "base_price_cents": cents})
    assert r.status_code == 201, r.text
    if ok:
        assert approve(a, r.json()["price_draft"]["id"], who=JAAN).status_code == 200
    return next(x["id"] for x in r.json()["product"]["extras"] if x["name"] == name)


def ln(a, sku, q, extras=None, **kw):
    return {"product_id": a.product_id(sku), "quantity": q, **({} if extras is None else {"extras": extras}), **kw}


def put(a, o, *lines):
    return a.c.put(f"/api/v1/orders/{o['id']}/lines", headers=a.h, json={"version": o["version"], "lines": list(lines)})


def cash(a, *lines, tendered=5000):
    return a.post("/api/v1/sales/cash", {"register_id": a.register_id("R1"), "lines": list(lines), "tendered_cents": tendered},
                  headers={"Idempotency-Key": str(uuid.uuid4())})


def sold(sale):
    return [(x["name"], x["quantity"], x["gross_cents"], x["extra_of"]) for x in sale["lines"]]


def ok(app):
    bad = {k: v for k, v in recon(app).items() if v["status"] == "fail"}
    assert not bad, bad


def test_the_till_offers_an_extra_once_its_price_is_approved(a):
    x = new_extra(a, ok=False)
    assert till(a)["KOHV"]["extras"] == []
    card = mgr(a, MARI).get(f"/api/v1/catalog/products/{a.product_id('KOHV')}").json()
    assert [(e["name"], e["base_price_cents"], e["from_base"]) for e in card["extras"]] == [("Kaerapiim", None, False)]
    assert approve(a, card_draft(a, x), who=JAAN).status_code == 200
    t = till(a)
    assert t["KOHV"]["extras"] == [{"id": x, "name": "Kaerapiim", "price_cents": 50, "sold_out": False}]
    assert t["SAI"]["extras"] == []
    assert not [p for p in t.values() if p["id"] == x]                  # no button of its own


def card_draft(a, pid):
    [d] = mgr(a, MARI).get(f"/api/v1/catalog/products/{pid}").json()["pending"]
    return d["id"]


def test_a_quick_sale_with_an_extra(a, app):
    milk, syrup = new_extra(a), new_extra(a, "Siirup", 30)
    a.open_drawer()
    q = a.post("/api/v1/sales/quote", {"lines": [ln(a, "KOHV", 2, [milk])], "register_id": a.register_id("R1")}).json()
    assert (q["total_cents"], [x["extra_of"] for x in q["lines"]]) == (600, [None, 1])
    r = cash(a, ln(a, "KOHV", 2, [syrup, milk], note="kuum"), ln(a, "SAI", 1))
    assert r.status_code == 201, r.text
    assert sold(r.json()) == [("Kohv", 2, 500, None), ("Kaerapiim", 2, 100, 1), ("Siirup", 2, 60, 1), ("Saiake", 1, 199, None)]
    text = a.get(f"/api/v1/sales/{r.json()['id']}/receipt.txt").text
    assert "\n+ Kaerapiim\n  2 x" in text
    [t] = a.get("/api/v1/kitchen/tickets").json()
    assert sorted((x["name"], x["quantity"], x["note"]) for x in t["lines"]) == [
        ("Kohv", 2, "+ Kaerapiim + Siirup · kuum"), ("Saiake", 1, None)]
    ok(app)


@pytest.mark.parametrize("case", ["not offered", "sold out", "another company"])
def test_an_extra_that_cannot_be_sold_is_refused(a, b, case):
    milk = new_extra(a)
    a.open_drawer()
    if case == "sold out":
        assert a.c.put(f"/api/v1/registers/{a.register_id('R1')}/sold-out", headers=a.h,
                       json={"product_id": milk, "sold_out": True}).status_code == 200
    line = {"not offered": ln(a, "SAI", 1, [milk]), "sold out": ln(a, "KOHV", 1, [milk]),
            "another company": ln(a, "KOHV", 1, [b.product_id("B-SECRET")])}[case]
    why = {"sold out": "sold_out"}.get(case, "extra_not_offered")
    r = cash(a, line)
    assert (r.status_code // 100, r.json()["error"]) == (4, why)
    o = open_order(a)
    r = put(a, o, line)
    assert (r.status_code // 100, r.json()["error"]) == (4, why)
    assert a.get("/api/v1/sales").json() == []


def test_a_table_bill_keeps_items_with_and_without_the_extra_apart(a, app):
    milk, syrup = new_extra(a), new_extra(a, "Siirup", 30)
    a.open_drawer()
    o = put(a, open_order(a), ln(a, "KOHV", 1, [milk]), ln(a, "KOHV", 2, [])).json()
    assert [[e["name"] for e in x["extras"]] for x in o["lines"]] == [["Kaerapiim"], []]
    assert bill(a, o["id"])["total_cents"] == 3 * 250 + 50
    o = send(a, o).json()["order"]
    [t] = a.get("/api/v1/kitchen/tickets").json()
    assert sorted((x["quantity"], x["note"] or "") for x in t["lines"]) == [(1, "+ Kaerapiim"), (2, "")]
    one, two = o["lines"]
    keep = ln(a, "KOHV", 2, line_id=two["line_id"])
    r = put(a, o, ln(a, "KOHV", 1, [syrup], line_id=one["line_id"]), keep)
    assert (r.status_code, r.json()["error"]) == (409, "note_locked")    # the cook has it already
    o = a.get(f"/api/v1/orders/{o['id']}").json()
    r = put(a, o, ln(a, "KOHV", 1, line_id=one["line_id"]), keep)        # a till that says nothing takes nothing off
    assert [e["id"] for e in r.json()["lines"][0]["extras"]] == [milk]
    sale = pay(a, o["id"], "card", 800, 800).json()["bill"]["sale_id"]
    assert sold(a.get(f"/api/v1/sales/{sale}").json()) == [("Kohv", 1, 250, None), ("Kaerapiim", 1, 50, 1), ("Kohv", 2, 500, None)]
    ok(app)


def test_a_split_and_a_merge_take_the_extras_along(a, app):
    milk = new_extra(a)
    a.open_drawer()
    o = send(a, put(a, open_order(a), ln(a, "KOHV", 2, [milk]), ln(a, "KOHV", 1, [])).json()).json()["order"]
    tables = {t["code"]: t["id"] for t in a.get("/api/v1/tables").json()}
    r = a.post(f"/api/v1/orders/{o['id']}/split", {"version": o["version"], "table_id": tables["A2"], "lines": [
        {"product_id": a.product_id("KOHV"), "quantity": 1, "line_id": o["lines"][0]["line_id"]}]})
    assert r.status_code == 200, r.text
    new = next(t["open_order"]["id"] for t in a.get("/api/v1/tables").json() if t["code"] == "A2")
    assert (bill(a, new)["total_cents"], bill(a, o["id"])["total_cents"]) == (300, 550)
    src, dst = (a.get(f"/api/v1/orders/{x}").json() for x in (new, o["id"]))
    r = a.post(f"/api/v1/orders/{src['id']}/merge", {"version": src["version"], "target_order_id": dst["id"], "target_version": dst["version"]})
    assert r.status_code == 200, r.text
    assert sorted((x["quantity"], len(x["extras"])) for x in a.get(f"/api/v1/orders/{o['id']}").json()["lines"]) == [(1, 0), (2, 1)]
    ok(app)


def test_a_void_tells_the_cook_which_one(a):
    milk = new_extra(a)
    o = send(a, put(a, open_order(a), ln(a, "KOHV", 1, [milk]), ln(a, "KOHV", 1, [])).json()).json()["order"]
    r = a.post(f"/api/v1/orders/{o['id']}/void", {"version": o["version"], "product_id": a.product_id("KOHV"), "quantity": 1,
                                                  "reason_code": "WRONG_ITEM", "line_id": o["lines"][0]["line_id"]},
               headers={"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code in (200, 201), r.text
    notes = [x["note"] for t in a.get("/api/v1/kitchen/tickets").json() if t["void"] for x in t["lines"]]
    assert notes == ["TÜHISTA (+ Kaerapiim) – vale toode"]
    assert bill(a, o["id"])["total_cents"] == 250


def test_an_open_bill_keeps_the_price_of_its_extra(a, app, clock):
    milk = new_extra(a)
    a.open_drawer()
    o = put(a, open_order(a), ln(a, "KOHV", 1, [milk])).json()
    clock.at += timedelta(minutes=5)
    assert approve(a, propose(a, milk, 90)["id"], who=JAAN).status_code == 200
    clock.at += timedelta(minutes=5)
    assert till(a)["KOHV"]["extras"][0]["price_cents"] == 90
    assert bill(a, o["id"])["total_cents"] == 300
    q = a.post("/api/v1/sales/quote", {"lines": [ln(a, "KOHV", 1, [milk])], "register_id": a.register_id("R1"), "order_id": o["id"]})
    assert q.json()["total_cents"] == 300
    assert pay(a, o["id"], "card", 300, 300).status_code == 201
    ok(app)


def test_a_discount_covers_the_extras_and_a_refund_takes_them_one_by_one(a, app):
    milk = new_extra(a)
    a.open_drawer()
    o = put(a, open_order(a), ln(a, "KOHV", 1, [milk])).json()
    r = a.c.put(f"/api/v1/orders/{o['id']}/lines/{a.product_id('KOHV')}/discount", headers=a.h, json={
        "version": o["version"], "line_id": o["lines"][0]["line_id"], "pct": 10, "reason_code": "REGULAR"})
    assert r.status_code == 200, r.text
    assert bill(a, o["id"])["total_cents"] == 225 + 45
    sale = cash(a, ln(a, "KOHV", 1, [milk])).json()
    r = a.as_role("manager", cashier=JAAN).post(f"/api/v1/sales/{sale['id']}/refunds", {"register_id": a.register_id("R1"), "reason": "klient tagastas",
                                                       "lines": [{"line_no": 2, "quantity": 1}]},
               headers={"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text
    assert r.json()["total_cents"] == 50
    ok(app)


def test_a_variant_offers_the_extras_of_its_base(a):
    make_oat_latte(a)
    syrup = new_extra(a, "Siirup", 30)
    a.open_drawer()
    assert [x["id"] for x in till(a)["KOHV-V2"]["extras"]] == [syrup]
    r = cash(a, ln(a, "KOHV-V2", 1, [syrup]))
    assert (r.status_code, r.json()["total_cents"]) == (201, 330)


def test_the_office_sets_the_order_and_only_sensible_extras(a):
    milk, syrup = new_extra(a), new_extra(a, "Siirup", 30)
    url = f"/api/v1/catalog/products/{a.product_id('KOHV')}/extras"
    m = mgr(a, MARI)
    r = m.put(url, {"extra_ids": [syrup, milk]})
    assert [x["name"] for x in r.json()["extras"]] == ["Siirup", "Kaerapiim"]
    for bad in ([syrup, syrup], [a.product_id("KOHV")], [10 ** 6]):
        assert m.put(url, {"extra_ids": bad}).status_code in (404, 409)
    r = m.put(f"/api/v1/catalog/products/{a.product_id('SAI')}/extras", {"extra_ids": [milk]})      # the same extra with another product
    assert r.status_code == 200, r.text
    assert [x["name"] for x in till(a)["SAI"]["extras"]] == ["Kaerapiim"]
    assert m.put(url, {"extra_ids": []}).json()["extras"] == []


def test_an_extra_takes_its_own_goods_from_stock(a, app):
    """The coffee has no stock settings; the milk is an item of the warehouse: two coffees take two."""
    from test_inventory import KG, stock_of
    from test_offline_refund_stock import setup_stock

    from axar_pos import worker

    milk = new_extra(a)
    adm = mgr(a, MARI)
    inv, _ = setup_stock(adm, 1, milk)
    a.open_drawer()
    before = stock_of(inv, inv["potato"])["qty_micro"]
    assert cash(a, ln(a, "KOHV", 2, [milk])).status_code == 201
    worker.run_once(app.state.request_factory, app.state.settings, "test-worker")
    assert before - stock_of(inv, inv["potato"])["qty_micro"] == 2 * KG


def test_a_sale_never_grows_past_what_a_receipt_can_hold(a):
    xs = [new_extra(a, f"Lisand {i}", 10) for i in range(10)]
    a.open_drawer()
    lines = [ln(a, "KOHV", 1, xs, note=f"nr {i}") for i in range(19)]
    r = cash(a, *lines, tendered=100_000)
    assert (r.status_code, r.json()["error"]) == (422, "too_many_lines")
    assert put(a, open_order(a), *lines).json()["error"] == "too_many_lines"
    assert cash(a, *lines[:18], tendered=100_000).status_code == 201     # 198 lines
