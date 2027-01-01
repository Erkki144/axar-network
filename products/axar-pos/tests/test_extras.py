"""Paid extras (owner 29.12): a part of the dish's line on a bill, a line of its own on the receipt.

Every expected sum is written out here. Kohv 2,50 and Saiake 1,99 are the suite's goods; Piim 0,40 and Siirup
0,60 are the extras made in the tests. SQLite and PostgreSQL (RLS)."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select
from test_auth import open_drawer, settings as real_settings, shop, world  # noqa: F401 - fixtures
from test_bill_same_item_twice import ok, order
from test_catalog_pricing import MARI, approve, mgr, till as menu
from test_edge_setup import central, make_till, till  # noqa: F401 - fixtures
from test_open_bill_price import failed
from test_order_void import void
from test_orders import open_order, send
from test_payments import bill, pay
from test_split_bill import split
from test_table_transfer import merge
from test_till_bills import by_card, deliver, failed_checks, kati, reg, tender, waiting  # noqa: F401 - fixtures

from axar_pos import catalog
from axar_pos.models import Product, ProductExtra, Sale, SaleLine


@pytest.fixture
def settings(request, clock, database_urls):
    from axar_pos.config import Settings
    if "shop" in request.fixturenames:
        return real_settings.__wrapped__(clock, database_urls)
    return Settings(database_url=database_urls[0], admin_database_url=database_urls[1], demo_identity=True, clock=clock)


def add(a, sku, name, cents, approved=True, **kw):
    r = mgr(a, MARI).post(f"/api/v1/catalog/products/{a.product_id(sku)}/extras", {"name": name, "price_cents": cents, **kw})
    out = ok(r, 201)
    if approved:
        ok(approve(a, out["price_draft"]["id"]))
    return next(x["id"] for x in out["product"]["extras"]["with_it"] if x["name"] == name)


@pytest.fixture
def coffee(a):
    """Kohv offered with Piim 0,40 and Siirup 0,60."""
    return {"piim": add(a, "KOHV", "Piim", 40), "siirup": add(a, "KOHV", "Siirup", 60)}


def put(a, o, rows):
    """rows: (sku, quantity, extras[, more])"""
    return a.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "lines": [
        {"product_id": a.product_id(sku), "quantity": q, "extras": xs, **(more[0] if more else {})} for sku, q, xs, *more in rows]})


def with_it(o):
    return [(ln["quantity"], [x["name"] for x in ln["extras"]]) for ln in o["lines"]]


def counter(a, rows, tendered=5000, key=None):
    return a.post("/api/v1/sales/cash", {"register_id": a.register_id(), "tendered_cents": tendered, "lines": [
        {"product_id": a.product_id(sku) if isinstance(sku, str) else sku, "quantity": q, "extras": xs} for sku, q, xs in rows]},
        headers={"Idempotency-Key": key or str(uuid.uuid4())})


def got(sale):
    return [(ln["name"], ln["quantity"], ln["gross_cents"], ln["extra_of"]) for ln in sale["lines"]]


def test_office_offers_an_extra_and_the_till_gets_it_once_its_price_is_approved(a):
    piim = add(a, "KOHV", "Piim", 40, approved=False)
    assert menu(a)["KOHV"]["extras"] == []                               # a draft price: offered nowhere
    r = mgr(a, MARI).post(f"/api/v1/catalog/products/{a.product_id('KOHV')}/extras", {"name": " piim ", "price_cents": 50})
    assert r.status_code == 409                                            # the same name twice: a double press adds nothing
    draft = mgr(a, MARI).get(f"/api/v1/catalog/products/{piim}").json()["pending"][0]
    ok(approve(a, draft["id"]))
    m = menu(a)
    assert m["KOHV"]["extras"] == [piim] and m["SAI"]["extras"] == [] and m["KOHV"]["extra"] is False
    x = next(p for p in m.values() if p["id"] == piim)
    assert (x["extra"], x["price_cents"], x["tax_category"], x["prep_station"]) == (True, 40, "standard", None)
    card = mgr(a, MARI).get(f"/api/v1/catalog/products/{piim}").json()["extras"]
    assert card["with_it"] == [] and [r["where"] for r in card["offered_with"]] == ["Kohv"]


def test_a_group_s_extra_is_offered_with_every_product_under_it_and_taken_away_again(a):
    m = mgr(a, MARI)
    top = ok(m.post("/api/v1/catalog/groups", {"name": "Joogid"}), 201)["id"]
    sub = ok(m.post("/api/v1/catalog/groups", {"name": "Kuumad", "parent_id": top}), 201)["id"]
    card = m.get(f"/api/v1/catalog/products/{a.product_id('KOHV')}").json()
    ok(m.put(f"/api/v1/catalog/products/{card['id']}", {"version": card["version"], "group_id": sub}))
    mesi = add(a, "KOHV", "Mesi", 30, group_id=top)
    ok(m.post(f"/api/v1/catalog/products/{card['id']}/extras", {"extra_id": mesi, "group_id": top}), 201)      # said again
    [row] = m.get(f"/api/v1/catalog/products/{card['id']}").json()["extras"]["with_it"]
    assert (row["where"], row["price_cents"], row["group_id"]) == ("Joogid", 30, top)
    assert menu(a)["KOHV"]["extras"] == [mesi] and menu(a)["SAI"]["extras"] == []
    ok(m.post(f"/api/v1/catalog/extras/{row['link_id']}/remove"))
    assert menu(a)["KOHV"]["extras"] == [] and m.post(f"/api/v1/catalog/extras/{row['link_id']}/remove").status_code == 404


def test_a_counter_sale_has_its_extras_as_lines_and_the_kitchen_under_the_dish(a, app, coffee):
    a.open_drawer()
    key = str(uuid.uuid4())
    rows = [("KOHV", 2, [coffee["piim"], coffee["siirup"], coffee["piim"]]), ("SAI", 1, [])]
    sale = ok(counter(a, rows, key=key), 201)
    assert got(sale) == [("Kohv", 2, 500, None), ("Piim", 4, 160, 1), ("Siirup", 2, 120, 1), ("Saiake", 1, 199, None)]
    assert sale["total_cents"] == 500 + 160 + 120 + 199
    assert ok(counter(a, rows, key=key))["id"] == sale["id"]             # the answer was lost
    assert counter(a, [("KOHV", 2, [coffee["piim"]]), ("SAI", 1, [])], key=key).status_code == 409
    [t] = a.get("/api/v1/kitchen/tickets").json()
    assert [(ln["name"], ln["quantity"], ln["extras"]) for ln in t["lines"]] == [("Kohv", 2, "+ 2 × Piim, + Siirup"), ("Saiake", 1, None)]
    receipt = a.get(f"/api/v1/sales/{sale['id']}/receipt.txt").text
    assert "+ Piim" in receipt and "+ Siirup" in receipt
    assert failed(app) == []


def test_the_quote_and_the_sale_say_the_same(a, coffee):
    a.open_drawer()
    lines = [{"product_id": a.product_id("KOHV"), "quantity": 3, "extras": [coffee["piim"]]}]
    q = ok(a.post("/api/v1/sales/quote", {"lines": lines, "register_id": a.register_id()}))
    assert q["total_cents"] == 3 * 250 + 3 * 40 and [x["extra_of"] for x in q["lines"]] == [None, 1]
    assert ok(counter(a, [("KOHV", 3, [coffee["piim"]])]), 201)["total_cents"] == 870


def test_what_is_not_offered_is_refused_and_an_extra_is_not_sold_alone(a, app, coffee):
    a.open_drawer()
    o = open_order(a, "A1")
    for rows in ([("SAI", 1, [coffee["piim"]])], [("KOHV", 1, [a.product_id("SAI")])], [("KOHV", 500, [coffee["piim"]] * 2)]):
        assert counter(a, rows, 1_000_000).json()["error"] == put(a, o, rows).json()["error"] == "extra_refused"
    assert counter(a, [(coffee["piim"], 1, [])]).json()["error"] == "extra_refused"
    r = a.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "lines": [{"product_id": coffee["piim"], "quantity": 1}]})
    assert r.json()["error"] == "extra_refused"
    ok(a.put(f"/api/v1/registers/{a.register_id()}/sold-out", {"product_id": coffee["piim"], "sold_out": True}))
    assert counter(a, [("KOHV", 1, [coffee["piim"]])]).json()["error"] == "sold_out"
    assert put(a, o, [("KOHV", 1, [coffee["piim"]])]).json()["error"] == "sold_out"
    with app.state.session_factory() as s:
        assert s.scalar(select(SaleLine.id).limit(1)) is None


def test_a_bill_keeps_a_plain_one_and_one_with_extras_apart(a, app, clock, coffee):
    a.open_drawer()
    o = ok(put(a, open_order(a, "A1"), [("KOHV", 1, []), ("KOHV", 2, [coffee["siirup"], coffee["piim"]])]))
    assert with_it(o) == [(1, []), (2, ["Piim", "Siirup"])] and bill(a, o["id"])["total_cents"] == 750 + 80 + 120
    [plain, rich] = o["lines"]
    twice = [("KOHV", 1, [coffee["piim"]], {"line_id": plain["line_id"]}), ("KOHV", 2, [coffee["piim"]], {"line_id": rich["line_id"]})]
    assert put(a, o, twice).status_code == 422                            # two lines that say the same
    # an older till that does not speak of extras changes the quantity and loses nothing
    o = ok(a.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "lines": [
        {"product_id": ln["product_id"], "quantity": 2, "line_id": ln["line_id"]} for ln in o["lines"]]}))
    assert with_it(o) == [(2, []), (2, ["Piim", "Siirup"])]
    clock.at += timedelta(minutes=5)
    with app.state.session_factory.begin() as s:                           # 0,40 → 0,90 while the bill is open
        p = s.get(Product, coffee["piim"])
        v = catalog.propose_price(s, "t-a", actor="mari", now=clock(), product_id=p.id, price_list_id=None, price_cents=90, reason="uus")
        catalog.approve_price(s, "t-a", v.id, approver="jaan", now=clock())
    clock.at += timedelta(minutes=1)
    assert bill(a, o["id"])["total_cents"] == 1000 + 80 + 120
    q = ok(a.post("/api/v1/sales/quote", {"order_id": o["id"], "lines": [
        {"product_id": ln["product_id"], "quantity": ln["quantity"], "extras": [x["product_id"] for x in ln["extras"]]} for ln in o["lines"]]}))
    assert q["total_cents"] == 1200
    assert pay(a, o["id"], "card", 1200, 1200).status_code == 201
    [sale] = a.get("/api/v1/sales").json()
    assert got(sale) == [("Kohv", 2, 500, None), ("Kohv", 2, 500, None), ("Piim", 2, 80, 2), ("Siirup", 2, 120, 2)]
    assert failed(app) == []


def test_the_kitchen_has_it_so_it_does_not_change_and_the_void_names_it(a, app, coffee):
    o = ok(put(a, open_order(a, "A1"), [("KOHV", 2, [coffee["piim"]]), ("KOHV", 1, [])]))
    assert [ln["extras"] for ln in send(a, o).json()["ticket"]["lines"]] == ["+ Piim", None]
    o = order(a, o["id"])
    rich = o["lines"][0]
    r = put(a, o, [("KOHV", 2, [], {"line_id": rich["line_id"]}), ("KOHV", 1, [coffee["piim"]], {"line_id": o["lines"][1]["line_id"]})])
    assert r.status_code == 409 and "extras" in r.json()["message"]
    r = a.post(f"/api/v1/orders/{o['id']}/void", {"version": o["version"], "product_id": rich["product_id"], "line_id": rich["line_id"],
                                                 "quantity": 1, "reason_code": "KITCHEN_ERROR"}, headers={"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code in (200, 201), r.text
    assert with_it(order(a, o["id"])) == [(1, ["Piim"]), (1, [])] and bill(a, o["id"])["total_cents"] == 290 + 250
    stop = [ln for t in a.get("/api/v1/kitchen/tickets").json() if t["void"] for ln in t["lines"]]
    assert [(ln["name"], ln["extras"]) for ln in stop] == [("Kohv", "+ Piim")]
    assert failed(app) == []


def test_extras_go_with_the_dish_to_another_table_and_back(a, app, coffee):
    a.open_drawer()
    o = ok(put(a, open_order(a, "A1"), [("KOHV", 3, [coffee["piim"]]), ("SAI", 1, [])]))
    send(a, o)
    o = order(a, o["id"])
    r = ok(split(a, o, "A2", [("KOHV", 1)]))
    second = open_order(a, "A2")
    assert with_it(second) == [(1, ["Piim"])] and (bill(a, o["id"])["total_cents"], bill(a, second["id"])["total_cents"]) == (580 + 199, 290)
    assert r["id"] == o["id"]
    second = ok(put(a, second, [("KOHV", 1, [coffee["piim"]], {"line_id": second["lines"][0]["line_id"]}), ("KOHV", 1, [])]))
    ok(merge(a, second, order(a, o["id"])))
    assert sorted(with_it(order(a, o["id"]))) == [(1, []), (1, []), (3, ["Piim"])]        # Saiake, the plain one, and the three
    assert bill(a, o["id"])["total_cents"] == 3 * 290 + 250 + 199
    assert failed(app) == []


def test_a_discount_takes_the_extras_too_and_a_refund_takes_one_line(a, app, coffee):
    a.open_drawer()
    o = ok(put(a, open_order(a, "A1"), [("KOHV", 1, [coffee["siirup"]])]))
    o = ok(a.put(f"/api/v1/orders/{o['id']}/lines/{a.product_id('KOHV')}/discount", {"version": o["version"], "pct": 10, "reason_code": "REGULAR"}))
    assert bill(a, o["id"])["total_cents"] == 225 + 54
    assert pay(a, o["id"], "cash", 279, 279, tendered_cents=1000).status_code == 201
    [sale] = a.get("/api/v1/sales").json()
    r = a.as_role("manager").refund(sale["id"], [(2, 1)])
    assert r.status_code == 201 and r.json()["total_cents"] == 54
    assert failed(app) == []


def test_another_company_can_not_offer_or_take_away(a, b, app, coffee):
    m = mgr(b, "mari")
    assert m.post(f"/api/v1/catalog/products/{b.product_id('B-SECRET')}/extras", {"extra_id": coffee["piim"]}).status_code == 404
    with app.state.session_factory() as s:
        link = s.scalar(select(ProductExtra.id).order_by(ProductExtra.id).limit(1))
    assert m.post(f"/api/v1/catalog/extras/{link}/remove").status_code == 404
    assert len(menu(a)["KOHV"]["extras"]) == 2


@pytest.mark.parametrize("body", [{}, {"name": "Juust"}, {"extra_id": 1, "name": "Juust", "price_cents": 1}, {"price_cents": 5}])
def test_half_an_answer_is_refused(a, body):
    assert mgr(a, MARI).post(f"/api/v1/catalog/products/{a.product_id('KOHV')}/extras", body).status_code == 422


def offline_extra(shop):
    """The centre offers Piim with Kohv, before the till is set up."""
    w = shop["w"]
    with w.app.state.session_factory.begin() as s:
        p = s.scalar(select(Product).where(Product.tenant_id == "t-a", Product.sku == "KOHV"))
        x, v = catalog.add_extra(s, "t-a", p.id, actor="mari", now=w.clock(), name="Piim", price_cents=40)
        catalog.approve_price(s, "t-a", v.id, approver="jaan", now=w.clock())
        return p.id, x.id


@pytest.fixture
def offered(shop):
    return offline_extra(shop)


def test_a_till_without_the_centre_sells_extras_and_the_centre_records_the_same(offered, shop, till, kati):  # noqa: F811
    coffee_id, piim = offered
    open_drawer(kati, reg(till), 1_000)
    till.up = False
    assert next(p for p in kati.get("/api/v1/products").json() if p["id"] == coffee_id)["extras"] == [piim]
    r = kati.post("/api/v1/sales/cash", {"register_id": reg(till), "tendered_cents": 1000, "lines": [
        {"product_id": coffee_id, "quantity": 2, "extras": [piim]}]}, {"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201 and r.json()["total_cents"] == 580
    o = kati.post(f"/api/v1/registers/{reg(till)}/express-order", {}).json()
    o = kati.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "lines": [
        {"product_id": coffee_id, "quantity": 1, "extras": [piim, piim]}]}).json()
    assert tender(kati, till, o["id"], "card", 330, 330)["bill"]["status"] == "paid"
    till.up = True
    deliver(till)
    assert waiting(shop) == []
    sales = sorted(central(shop, Sale), key=lambda x: x.total_cents)
    assert [x.total_cents for x in sales] == [330, 580]
    lines = sorted((x.quantity, x.gross_cents, x.extra_of) for x in central(shop, SaleLine) if x.product_id == piim)
    assert lines == [(2, 80, 1), (2, 80, 1)]
    assert failed_checks(shop) == []


def test_a_till_s_entry_can_not_tie_an_extra_to_anything(offered, shop, till, kati):  # noqa: F811
    from axar_pos import services, sync
    line = services.LineRequest
    good = [line(1, 2), line(5, 2), line(6, 4), line(2, 1)]
    assert sync._extra_lines({"extra_of": [[2, 1], [3, 1]]}, good) == {2: 1, 3: 1} and sync._extra_lines({}, good) == {}
    for rows in ("x", [2, 1], [[2]], [[1, 1]], [[2, 2]], [[3, 1]], [[4, 1]], [[2, 1], [2, 1]], [[2, 1], [3, 2]], [[5, 1]], [[True, 1]]):
        with pytest.raises(sync._Quarantine):
            sync._extra_lines({"extra_of": rows}, good)
    # 0111: an extra goes with its dish's discount or takes less (its product may take none), never more or another one.
    off = {"discount_pct": 10, "discount_reason": "REGULAR"}
    for mine in ({}, off, {**off, "discount_pct": 5}):
        assert sync._extra_lines({"extra_of": [[2, 1]]}, [line(1, 1, **off), line(5, 1, **mine)]) == {2: 1}
    for dish, mine in ((off, {**off, "discount_pct": 11}), (off, {**off, "discount_reason": "STAFF"}),
                       (off, {**off, "discount_name": "Tudeng"}), ({}, off)):
        with pytest.raises(sync._Quarantine):
            sync._extra_lines({"extra_of": [[2, 1]]}, [line(1, 1, **dish), line(5, 1, **mine)])
