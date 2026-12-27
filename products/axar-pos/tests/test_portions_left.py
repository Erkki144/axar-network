"""„Jääb 4“: how many more of an offer the goods are enough for, told on the till.

Who and when: the cashier and the waiter, at a glance, with no press. Scenarios written before the code:
- few left: a number; plenty: nothing; goods never received here: nothing is claimed; stock below zero: 0, still sold.
- one number all the way: basket -> paid -> goods taken by the worker. It never jumps back up in between.
- another table's open bill counts, whole or partly paid; a closed or voided one does not count twice.
- two offers share an ingredient; a line takes the same goods twice; the scarcest goods decide.
- a variant follows its base until it has goods of its own; made goods count as made, not as what could be made.
- another place's stock, another company's stock, and a place without a sales warehouse.
- a recipe that holds from tomorrow does not count today.
- nothing is written and nothing is refused.
Runs on SQLite and PostgreSQL (AXAR_TEST_PG)."""

from __future__ import annotations

from sqlalchemy import func, select

from axar_pos.models import AuthEvent, DiningTable, Location, Order, OrderLine, OutboxEvent, Warehouse
from test_inventory import KG, deliver, inv, recipe, run_worker  # noqa: F401  (inv is a fixture)
from test_payments import open_bill, pay
from test_variant_stock import G, _setup


def left(api, *basket, register="R1"):
    r = api.post(f"/api/v1/registers/{api.register_id(register)}/left", {"lines": [{"product_id": p, "quantity": q} for p, q in basket]})
    assert r.status_code == 200, r.text
    return {int(k): v for k, v in r.json()["left"].items()}


def test_one_number_from_the_basket_to_the_goods_taken(a, inv):  # noqa: F811
    recipe(inv)                                                          # 200 g each
    assert left(a) == {}                                                 # potatoes never came: nothing is claimed
    deliver(inv, qty=int(2.3 * KG))                                      # 11.5 portions
    assert left(a) == {}                                                 # 11: more than a cashier needs to know
    supp = inv["supp"]
    assert left(a, (supp, 1)) == {supp: 10}
    assert left(a, (supp, 4)) == {supp: 7}
    a.open_drawer()
    assert a.sell([("SUPP", 4)], 10_000).status_code == 201
    assert left(a) == {supp: 7}                                          # paid, the worker has not run
    run_worker(inv)
    assert left(a) == {supp: 7}
    assert left(a, (supp, 7)) == {supp: 0} and left(a, (supp, 9)) == {supp: 0}
    assert a.sell([("SUPP", 9)], 20_000).status_code == 201              # advice only: the delivery may not be entered yet
    run_worker(inv)
    assert left(a) == {supp: 0}
    deliver(inv, doc_no="SL-2", qty=2 * KG)
    assert left(a) == {supp: 7 - 9 + 10}


def test_other_tables_count_until_their_goods_are_taken(a, inv):  # noqa: F811
    recipe(inv)
    deliver(inv, qty=2 * KG)
    supp = inv["supp"]
    a.open_drawer()
    o = open_bill(a, [("SUPP", 3)])
    assert left(a) == {supp: 7} and left(a, (supp, 2)) == {supp: 5}
    total = a.get(f"/api/v1/orders/{o['id']}/bill").json()["total_cents"]
    assert pay(a, o["id"], "cash", 1000, total, tendered_cents=1000).status_code in (200, 201)
    assert left(a) == {supp: 7}                                          # partly paid: still one bill of three
    assert pay(a, o["id"], "cash", total - 1000, total, tendered_cents=total - 1000).status_code in (200, 201)
    assert left(a) == {supp: 7}
    run_worker(inv)
    assert left(a) == {supp: 7}
    open_bill(a, [], table="A2")
    assert left(a) == {supp: 7}


def test_a_counter_sale_being_paid_by_card_counts_once(a, inv):  # noqa: F811
    """Its basket stands on the till's hidden table meanwhile. The other till of the place sees it too."""
    recipe(inv)
    deliver(inv, qty=2 * KG)
    supp = inv["supp"]
    a.open_drawer()
    o = a.post(f"/api/v1/registers/{a.register_id()}/express-order").json()
    r = a.c.put(f"/api/v1/orders/{o['id']}/lines", headers=a.h, json={"version": o["version"], "lines": [{"product_id": supp, "quantity": 3}]})
    assert r.status_code == 200, r.text
    assert left(a, (supp, 3)) == {supp: 7}
    assert left(a, register="R2") == {supp: 7}


def test_shared_goods_and_the_scarcest_decide(a, inv):  # noqa: F811
    m = inv["m"]
    salt = m.post("/api/v1/inventory/items", {"name": "Sool", "kind": "ingredient", "uom": "kg"}).json()["id"]
    leek = m.post("/api/v1/inventory/items", {"name": "Porru", "kind": "ingredient", "uom": "kg"}).json()["id"]
    pot, supp, supp2 = inv["potato"], inv["supp"], inv["supp2"]
    for product, lines in ((supp, [(pot, 100 * G), (salt, 1 * G), (pot, 100 * G)]), (supp2, [(pot, 400 * G), (leek, 500 * G)])):
        r = m.post("/api/v1/inventory/recipes", {"product_id": product, "valid_from": "2026-01-01",
                                                 "lines": [{"item_id": i, "qty_micro": q} for i, q in lines]})
        if r.status_code != 201:                                         # one line per goods: then it is one line of 200 g
            r = m.post("/api/v1/inventory/recipes", {"product_id": product, "valid_from": "2026-01-01",
                                                     "lines": [{"item_id": pot, "qty_micro": 200 * G}, {"item_id": salt, "qty_micro": 1 * G}]})
        assert r.status_code == 201, r.text
    deliver(inv, qty=2 * KG, extra_lines=[{"item_id": leek, "qty_micro": int(1.2 * KG), "net_cents": 300, "vat_rate_bp": 2400}])
    assert left(a) == {supp: 10, supp2: 2}                               # salt is not known here and says nothing; leek is scarcer
    assert left(a, (supp2, 2)) == {supp: 6, supp2: 0}                    # the big one takes the potatoes of the small one


def test_a_variant_follows_its_base_until_it_has_its_own(a, inv):  # noqa: F811
    items, tav, kaer = _setup(a, inv)                                    # oat 4 l = 20 portions, milk 10 l = 50, beans 1 kg = 55
    kohv = a.product_id("KOHV")
    assert left(a, (kaer["id"], 15)) == {kaer["id"]: 5}
    got = left(a, (tav["id"], 46))
    assert got[tav["id"]] == got[kohv] == 4 and got[kaer["id"]] == 9     # milk is short for two, beans for the third
    assert items


def test_made_goods_count_as_made(a, inv):  # noqa: F811
    m = inv["m"]
    base = m.post("/api/v1/inventory/items", {"name": "Supipõhi", "kind": "finished", "uom": "kg"})
    assert base.status_code == 201, base.text
    base = base.json()["id"]
    for body in ({"output_item_id": base, "yield_micro": KG, "lines": [{"item_id": inv["potato"], "qty_micro": KG}]},
                 {"product_id": inv["supp"], "lines": [{"item_id": base, "qty_micro": 250 * G}]}):
        assert m.post("/api/v1/inventory/recipes", {"valid_from": "2026-01-01", **body}).status_code == 201
    deliver(inv, qty=2 * KG)
    assert left(a) == {}                                                 # none was ever made: nothing is known about it
    r = m.post("/api/v1/inventory/production", {"output_item_id": base, "warehouse_id": inv["wh"], "batches": 1},
               headers={"Idempotency-Key": "batch-one"})
    assert r.status_code in (200, 201), r.text
    assert left(a) == {inv["supp"]: 4}                                   # not 8: a sale takes only what stands ready


def test_only_this_place_this_company_and_todays_recipe(a, b, inv, app):  # noqa: F811
    recipe(inv)
    deliver(inv, qty=1 * KG)
    supp = inv["supp"]
    assert left(a) == {supp: 5} and left(b) == {}
    assert inv["m"].post("/api/v1/inventory/recipes", {"product_id": supp, "valid_from": "2099-01-01",
                                                       "lines": [{"item_id": inv["potato"], "qty_micro": KG}]}).status_code == 201
    assert left(a) == {supp: 5}
    with app.state.session_factory() as s:                               # another place keeps its own, and says nothing here
        loc = Location(tenant_id="t-a", code="L9", name="Teine koht")
        s.add(loc)
        s.flush()
        s.add(Warehouse(tenant_id="t-a", location_id=loc.id, code="W9", name="Teine ladu", is_default=True))
        s.commit()
        other = s.scalar(select(Warehouse.id).where(Warehouse.code == "W9", Warehouse.tenant_id == "t-a"))
    r = inv["m"].post("/api/v1/inventory/transfers", {"from_warehouse_id": inv["wh"], "to_warehouse_id": other,
                                                      "lines": [{"item_id": inv["potato"], "qty_micro": 600 * G}]},
                      headers={"Idempotency-Key": "to-the-other"})
    assert r.status_code == 201, r.text
    assert left(a) == {supp: 2}
    with app.state.session_factory() as s:                               # nor does a bill of that place take from here
        table = DiningTable(tenant_id="t-a", location_id=s.get(Warehouse, other).location_id, code="K1", name="Kai 1")
        s.add(table)
        s.flush()
        now = inv["settings"].clock()
        s.add(Order(id="kai-1", tenant_id="t-a", location_id=table.location_id, table_id=table.id, opened_by="x", created_at=now, updated_at=now))
        s.flush()
        s.add(OrderLine(order_id="kai-1", tenant_id="t-a", product_id=supp, quantity=1))
        s.commit()
    assert left(a) == {supp: 2}


def test_the_back_store_does_not_count_and_goods_sold_but_never_received_claim_nothing(a, inv):  # noqa: F811
    recipe(inv)
    a.open_drawer()
    assert a.sell([("SUPP", 1)], 2_000).status_code == 201               # nobody entered the delivery
    run_worker(inv)
    assert left(a) == {}                                                 # minus one, but of goods this place never counted
    deliver(inv, qty=1 * KG)
    back = inv["m"].post("/api/v1/inventory/warehouses", {
        "location_id": a.get("/api/v1/registers").json()[0]["location"]["id"], "code": "TAGA", "name": "Tagaladu"}).json()["id"]
    r = inv["m"].post("/api/v1/inventory/transfers", {"from_warehouse_id": inv["wh"], "to_warehouse_id": back,
                                                      "lines": [{"item_id": inv["potato"], "qty_micro": 200 * G}]},
                      headers={"Idempotency-Key": "to-the-back"})
    assert r.status_code == 201, r.text
    assert left(a) == {inv["supp"]: 3}                                   # 1000 - 200 - 200 = 600 g where the sales take from
    r = inv["m"].put(f"/api/v1/inventory/warehouses/{back}", {"is_default": True})
    assert r.status_code == 200, r.text
    assert left(a) == {inv["supp"]: 1}                                   # „Müük võtab siit“ moved to the back store: 200 g


def test_it_writes_nothing_and_wrong_input_is_refused(a, b, inv, app):  # noqa: F811
    recipe(inv)
    deliver(inv, qty=1 * KG)

    def written():
        with app.state.session_factory() as s:
            return s.scalar(select(func.count()).select_from(OutboxEvent)), s.scalar(select(func.count()).select_from(AuthEvent))
    before = written()
    left(a, (inv["supp"], 1), (999_999, 3))                              # an unknown product is somebody's old basket: no claim
    url = f"/api/v1/registers/{a.register_id()}/left"
    assert a.post(url, {"lines": [{"product_id": inv["supp"], "quantity": 0}]}).status_code == 422
    assert a.post(url, {"lines": [], "location_id": 1}).status_code == 422
    assert b.post(url, {"lines": []}).status_code == 404                 # another company's till
    assert written() == before
