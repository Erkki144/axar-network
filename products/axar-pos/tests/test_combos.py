"""Combos (owner 30.12, docs/KOMPLEKTID_K6.md): several products at one approved price. Kohv 2,50 and Saiake 1,99
(9 % VAT and 24 % are told apart below). Every cent is written out. SQLite and PostgreSQL (RLS)."""

import random
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select, text
from test_auth import shop, world  # noqa: F401 - fixtures
from test_bill_discount import cash, counter, off, pcts, settings  # noqa: F401 - fixture
from test_bill_same_item_twice import ok, open_order, split
from test_discounts import discount, m  # noqa: F401 - fixture
from test_named_discounts import limit
from test_payments import bill
from test_table_transfer import merge

from axar_pos import combos, reconcile
from axar_pos.models import ComboVersion, KitchenTicketLine, Product


def office(c):
    return c.app.state.session_factory.begin()


@pytest.fixture
def a(a, app):  # noqa: F811 - the same till; its database is at hand
    a.app = app
    return a


def approve(c, version_id, status=200):
    r = c.as_role("manager", cashier="teine").post(f"/api/v1/catalog/combos/versions/{version_id}/approve", {})
    assert r.status_code == status, r.text
    return r


def propose(c, name="Hommik", cents=400, parts=(("KOHV",), ("SAI",)), **kw):
    combo = kw.pop("combo_id", None)
    body = {"name": name, "price_cents": cents, "parts": [{"products": [c.product_id(x) for x in p]} for p in parts], **kw}
    call = c.as_role("manager", cashier="esimene")
    return call.put(f"/api/v1/catalog/combos/{combo}", body) if combo else call.post("/api/v1/catalog/combos", body)


def make(c, *args, **kw):
    r = propose(c, *args, **kw)
    assert r.status_code in (200, 201), r.text
    approve(c, r.json()["version_id"])
    return r.json()["combo_id"]


def part(c, sku, combo, no=1, qty=1, **kw):
    return {"product_id": c.product_id(sku), "quantity": qty, "combo": combo and {"id": combo, "no": no}, **kw}


def put(c, o, lines):
    return c.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "lines": lines})


def back(o, **change):
    """The lines as the till sends them back."""
    return [{"line_id": x["line_id"], "product_id": x["product_id"], "quantity": x["quantity"], "note": x["note"], "course": x["course"],
             "extras": [e["product_id"] for e in x["extras"]], "combo": x["combo"] and {"id": x["combo"]["id"], "no": x["combo"]["no"]}, **change}
            for x in o["lines"]]


def table(c, combo, qty=1, name="A1"):
    o = open_order(c, name)
    return ok(put(c, o, [part(c, "KOHV", combo, qty=qty), part(c, "SAI", combo, qty=qty)]))


def owed(c, o):
    return bill(c, o["id"])["total_cents"]


def right(c):
    with c.app.state.session_factory() as s:
        return [x for x in reconcile.check(s, "t-a")["checks"] if x["status"] == "fail"] == []


# ------------------------------------------------------------------ the cents


def test_the_difference_is_shared_by_the_prices_and_the_leftover_cent_goes_to_the_largest_remainder():
    assert combos.split([650, 260], 790) == [86, 34]                                  # 5,64 + 2,26
    assert combos.split([100, 100, 100], 200) == [34, 33, 33]                         # equal: the first one
    assert combos.split([250, 199], 449) == [0, 0]
    with pytest.raises(combos.ComboRefused):
        combos.split([250, 199], 450)
    rnd = random.Random(30)
    for _ in range(20_000):
        units = [rnd.choice((0, 1, rnd.randint(1, 3000))) for _ in range(rnd.randint(2, 6))]
        if not (whole := sum(units)):
            continue
        cents = rnd.randint(1, whole)
        each = combos.split(units, cents)
        assert sum(units) - sum(each) == cents and all(0 <= x <= u for x, u in zip(each, units)), (units, cents, each)


# ------------------------------------------------------------------ OFFICE


def test_a_combo_is_sold_only_after_a_second_person_has_approved_it(a):
    r = ok(propose(a), 201)
    assert ok(a.get("/api/v1/combos")) == []
    own = a.as_role("manager", cashier="esimene")
    assert own.post(f"/api/v1/catalog/combos/versions/{r['version_id']}/approve", {}).status_code == 403
    assert ok(own.get("/api/v1/catalog/combos"))[0]["waits"]["own"]
    approve(a, r["version_id"])
    [x] = ok(a.get("/api/v1/combos"))
    assert (x["name"], x["price_cents"], x["offered"]) == ("Hommik", 400, True)
    assert [p["products"] for p in x["parts"]] == [[a.product_id("KOHV")], [a.product_id("SAI")]]
    approve(a, r["version_id"], 409)
    # New words wait beside the ones that are sold; the proposer takes them back.
    n = ok(propose(a, cents=390, combo_id=r["combo_id"]))
    assert ok(a.get("/api/v1/combos"))[0]["price_cents"] == 400
    ok(own.post(f"/api/v1/catalog/combos/versions/{n['version_id']}/reject", {}))
    assert ok(own.get("/api/v1/catalog/combos"))[0]["waits"] is None


@pytest.mark.parametrize("kw,why", [
    ({"cents": 450}, "cost less"), ({"parts": (("KOHV", "SAI"), ("SAI",)), "cents": 399}, "cost less"),
    ({"name": " "}, "name"), ({"name": "Teine"}, None)])
def test_office_says_what_can_not_be_a_combo(a, kw, why):
    r = propose(a, **kw)
    assert (r.status_code, r.json().get("error")) == ((422, "combo_refused") if why else (201, None)), r.text
    assert why is None or why in r.json()["message"]


def test_a_product_that_takes_no_discount_is_not_in_a_combo(a):
    limit(a, "SAI", 0)
    r = propose(a)
    assert r.status_code == 422 and "takes no discount" in r.json()["message"]
    limit(a, "SAI", 1)                                                                  # little is not nothing
    combo = make(a)
    limit(a, "SAI", 0)                                                                  # said later: not sold any more
    assert not ok(a.get("/api/v1/combos"))[0]["offered"]
    a.open_drawer()
    assert put(a, counter(a, [("KOHV", 1)]), [part(a, "KOHV", combo), part(a, "SAI", combo)]).status_code == 422


def test_two_combos_of_one_name_and_two_proposals(a):
    make(a)
    assert propose(a, name="hommik").status_code == 409
    r = ok(propose(a, name="Lõuna"), 201)
    other = a.as_role("manager", cashier="teine")
    body = {"name": "Lõuna", "price_cents": 380, "parts": [{"products": [a.product_id(x)]} for x in ("KOHV", "SAI")]}
    assert other.put(f"/api/v1/catalog/combos/{r['combo_id']}", body).status_code == 409   # somebody else's waits
    ok(propose(a, name="Lõuna", cents=390, combo_id=r["combo_id"]))                      # one's own is replaced


def test_the_day_and_the_switch(a):
    combo = make(a, days=0b0000001)                                                       # Mondays; the clock stands on a Tuesday
    assert ok(a.get("/api/v1/combos")) == []
    a.open_drawer()
    o = counter(a, [("KOHV", 1)])
    r = put(a, o, [part(a, "KOHV", combo), part(a, "SAI", combo)])
    assert (r.status_code, r.json()["error"]) == (409, "combo_changed")
    ok(approve(a, ok(propose(a, combo_id=combo, days=0b0000010))["version_id"]))
    assert len(ok(a.get("/api/v1/combos"))) == 1
    own = a.as_role("manager")
    ok(own.put(f"/api/v1/catalog/combos/{combo}/active", {"active": False}))
    assert ok(a.get("/api/v1/combos")) == []
    assert put(a, o, [part(a, "KOHV", combo), part(a, "SAI", combo)]).status_code == 409


# ------------------------------------------------------------------ the counter


def quote(c, lines, **kw):
    return c.post("/api/v1/sales/quote", {"register_id": c.register_id("R1"), "lines": lines, **kw})


def test_a_combo_at_the_counter(a):
    a.open_drawer()
    combo = make(a)
    lines = [part(a, "KOHV", combo, qty=2), part(a, "SAI", combo, qty=2), {"product_id": a.product_id("SAI"), "quantity": 1}]
    q = ok(quote(a, lines))
    # 2,50 + 1,99 = 4,49 → 4,00: 0,27 and 0,22 off each
    assert [(x["gross_cents"], x["discount_cents"], x["combo_name"]) for x in q["lines"]] == [
        (446, 54, "Hommik"), (354, 44, "Hommik"), (199, 0, None)]
    assert q["total_cents"] == 999
    sale = ok(a.post("/api/v1/sales/cash", {"register_id": a.register_id("R1"), "lines": lines, "tendered_cents": 1000},
                     headers={"Idempotency-Key": "combo-cash-1"}), 201)
    assert sale["total_cents"] == 999 and [x["combo_no"] for x in sale["lines"]] == [1, 1, None]
    assert [x["vat_cents"] for x in sale["lines"]] == [x["vat_cents"] for x in q["lines"]]
    assert right(a)
    # A repeat of the same request after a new price is the same sale.
    approve(a, ok(propose(a, cents=350, combo_id=combo))["version_id"])
    again = a.post("/api/v1/sales/cash", {"register_id": a.register_id("R1"), "lines": lines, "tendered_cents": 1000},
                   headers={"Idempotency-Key": "combo-cash-1"})
    assert again.status_code == 200 and again.json()["id"] == sale["id"]


def test_a_counter_basket_takes_the_price_of_now(a):
    a.open_drawer()
    combo = make(a)
    o = ok(put(a, counter(a, [("KOHV", 1)]), [part(a, "KOHV", combo), part(a, "SAI", combo)]))
    assert owed(a, o) == 400
    approve(a, ok(propose(a, cents=350, combo_id=combo))["version_id"])
    o = ok(put(a, o, back(o)))
    assert owed(a, o) == 350
    o = ok(put(a, o, [part(a, "KOHV", None)]))
    assert owed(a, o) == 250


@pytest.mark.parametrize("lines", [
    lambda a, c: [part(a, "KOHV", c)], lambda a, c: [part(a, "KOHV", c), part(a, "KOHV", c)],
    lambda a, c: [part(a, "KOHV", c, qty=2), part(a, "SAI", c)], lambda a, c: [part(a, "KOHV", c), part(a, "KOHV", c, note="x")],
    lambda a, c: [part(a, "KOHV", c), part(a, "SAI", 999)]])
def test_half_a_combo_is_not_a_combo(a, lines):
    a.open_drawer()
    combo = make(a)
    assert quote(a, lines(a, combo)).status_code in (409, 422)
    assert put(a, open_order(a, "A1"), lines(a, combo)).status_code in (409, 422)


def test_no_other_discount_on_a_combo(a):
    a.open_drawer()
    combo = make(a)
    lines = [part(a, "KOHV", combo), part(a, "SAI", combo), {"product_id": a.product_id("KOHV"), "quantity": 1}]
    q = ok(quote(a, lines, discount={"pct": 10, "reason_code": "PROMO"}))
    assert q["total_cents"] == 400 + 225                                               # the whole sale's passes it by
    assert quote(a, [{**lines[0], "own": {"pct": 10, "reason_code": "PROMO"}}, *lines[1:]]).status_code == 422
    assert quote(a, [{**lines[0], "discount_pct": 10, "discount_reason": "PROMO"}, *lines[1:]]).status_code == 422
    o = ok(put(a, open_order(a, "A1"), lines))
    o = ok(off(a, o, 10))
    assert owed(a, o) == 625 and pcts(o) == [None, None, 10]
    r = a.put(f"/api/v1/orders/{o['id']}/lines/{a.product_id('SAI')}/discount",
              {"version": o["version"], "pct": 5, "reason_code": "PROMO", "line_id": o["lines"][1]["line_id"]})
    assert (r.status_code, r.json()["error"]) == (422, "discount_refused")
    only = table(a, combo, name="A2")
    assert off(a, only, 10).status_code == 422                                          # nothing on it takes one


def test_two_coffees_and_a_bun_in_any_order(a):
    """2,50 + 2,50 + 1,99 = 6,99 for 6,00: 0,99 off, by the prices 0,354 + 0,354 + 0,282; the leftover cents go to the coffee."""
    a.open_drawer()
    combo = make(a, cents=600, parts=(("SAI",), ("KOHV",), ("KOHV",)))
    for lines in (["KOHV", "KOHV", "SAI"], ["KOHV", "SAI", "KOHV"], ["SAI", "KOHV", "KOHV"]):
        q = ok(quote(a, [part(a, x, combo) for x in lines]))
        assert sorted((x["name"], x["discount_cents"]) for x in q["lines"]) == [("Kohv", 35), ("Kohv", 36), ("Saiake", 28)]
    o = ok(put(a, open_order(a, "A1"), [part(a, x, combo) for x in ("KOHV", "SAI", "KOHV")]))
    o = ok(put(a, o, back(o, quantity=2)))
    assert owed(a, o) == 1200
    ok(cash(a, o, 1200), 201)
    o = ok(put(a, counter(a, [("KOHV", 1)]), [part(a, x, combo) for x in ("SAI", "KOHV", "KOHV")]))
    ok(cash(a, o, 600), 201)
    assert right(a)


def test_a_choice_that_only_one_part_has_is_not_taken_by_another(a):
    a.open_drawer()
    combo = make(a, cents=380, parts=(("KOHV", "SAI"), ("SAI",)))
    for lines in (["KOHV", "SAI"], ["SAI", "KOHV"], ["SAI", "SAI"]):
        assert ok(quote(a, [part(a, x, combo) for x in lines]))["total_cents"] == 380
    assert quote(a, [part(a, "KOHV", combo), part(a, "KOHV", combo)]).status_code == 409


def test_a_new_combo_after_an_ended_one_takes_any_number(a):
    a.open_drawer()
    combo = make(a)
    o = table(a, combo)
    o = ok(put(a, o, [{**x, "combo": None} for x in back(o)]))
    assert owed(a, o) == 449
    o = ok(put(a, o, [*back(o), part(a, "KOHV", combo), part(a, "SAI", combo)]))
    assert owed(a, o) == 849 and len({x["combo"]["no"] for x in o["lines"] if x["combo"]}) == 1
    ok(cash(a, o, 850), 201)
    assert right(a)


def test_the_receipt_and_the_bill_name_the_combo(a):
    a.open_drawer()
    o = table(a, make(a))
    before = a.get(f"/api/v1/orders/{o['id']}/bill.txt").text
    sale = ok(cash(a, o, 400), 201)
    for text in (before, a.get(f"/api/v1/sales/{sale['id']}/receipt.txt").text):
        assert text.count("  Komplekt Hommik") == 2 and "None" not in text and "Soodustus" not in text


# ------------------------------------------------------------------ a table's bill


def test_the_bill_keeps_the_price_it_was_ordered_at(a):
    a.open_drawer()
    combo = make(a)
    o = table(a, combo)
    approve(a, ok(propose(a, cents=350, combo_id=combo))["version_id"])
    ok(a.as_role("manager").put(f"/api/v1/catalog/combos/{combo}/active", {"active": False}))
    assert owed(a, o) == 400
    o = ok(put(a, o, back(o, quantity=3)))                                               # more of it, at its price
    assert owed(a, o) == 1200
    q = ok(quote(a, [{k: v for k, v in x.items() if k not in ("line_id", "course")} for x in back(o)], order_id=o["id"]))
    assert q["total_cents"] == 1200                                                     # what the till shows


def test_the_lines_stay_together_until_the_combo_is_ended(a):
    a.open_drawer()
    combo = make(a)
    o = table(a, combo, 2)
    both = back(o)
    for wrong in ([both[0]], [both[0], {**both[1], "quantity": 1}], [both[0], {**both[1], "combo": None}]):
        assert put(a, o, wrong).status_code == 422
    # A till that knows nothing of combos keeps them.
    o = ok(put(a, o, [{k: v for k, v in x.items() if k != "combo"} for x in both]))
    assert owed(a, o) == 800
    o = ok(put(a, o, back(o, combo=None)))
    assert owed(a, o) == 2 * 449 and [x["combo"] for x in o["lines"]] == [None, None]
    o = ok(put(a, o, back(o)[:1]))                                                       # now each is a line of its own
    assert owed(a, o) == 500
    assert put(a, o, [{**back(o)[0], "combo": {"id": combo, "no": 1}}, part(a, "SAI", combo)]).status_code == 422
    o = ok(put(a, o, [*back(o), part(a, "KOHV", combo, 2), part(a, "SAI", combo, 2)]))
    assert owed(a, o) == 900


def test_a_combo_moves_whole_to_another_bill_and_back(a):
    a.open_drawer()
    combo = make(a)
    o = table(a, combo, 3)
    kohv, sai = (x["line_id"] for x in o["lines"])
    K, S = a.product_id("KOHV"), a.product_id("SAI")

    def row(pid, qty, line):
        return {"product_id": pid, "quantity": qty, "line_id": line}
    assert split(a, o, "A2", [row(K, 1, kohv)]).status_code == 422
    assert split(a, o, "A2", [row(K, 2, kohv), row(S, 1, sai)]).status_code == 422
    r = ok(split(a, o, "A2", [row(S, 1, sai), row(K, 1, kohv)]))
    left, went = r, ok(a.get(f"/api/v1/orders/{r['split_to']}"))
    assert (owed(a, left), owed(a, went)) == (800, 400)
    # The same combo is on both bills: joined again they stay two combos, and nobody owes a cent more or less.
    whole = ok(merge(a, went, left))
    assert owed(a, whole) == 1200 and sorted(x["combo"]["no"] for x in whole["lines"]) == [1, 1, 2, 2]
    whole = ok(put(a, whole, back(whole)))
    ok(a.post(f"/api/v1/orders/{whole['id']}/payments", {"method": "cash", "register_id": a.register_id("R1"), "amount_cents": 1200,
                                                         "tendered_cents": 1200, "expected_total_cents": 1200},
              headers={"Idempotency-Key": "combo-pay-1"}), 201)
    assert right(a)


def test_a_plain_line_and_a_part_of_a_combo_never_become_one(a):
    a.open_drawer()
    combo = make(a)
    o, plain = table(a, combo), ok(put(a, open_order(a, "A2"), [part(a, "KOHV", None)]))
    whole = ok(merge(a, plain, o))
    assert len(whole["lines"]) == 3 and owed(a, whole) == 650


def test_a_part_the_kitchen_has_is_voided(a):
    a.open_drawer()
    with office(a) as s:
        for p in s.scalars(select(Product).where(Product.tenant_id == "t-a", Product.sku.in_(("KOHV", "SAI")))):
            p.prep_station = "bar" if p.sku == "KOHV" else "kitchen"
    combo = make(a)
    o = table(a, combo, 2)
    ok(a.post(f"/api/v1/orders/{o['id']}/kitchen", {"version": o["version"]}, headers={"Idempotency-Key": "combo-send-1"}), 201)
    with office(a) as s:
        assert {(x.name, x.station, x.combo_name) for x in s.scalars(select(KitchenTicketLine))} == {
            ("Kohv", "bar", "Hommik"), ("Saiake", "kitchen", "Hommik")}
    o = ok(a.get(f"/api/v1/orders/{o['id']}"))
    r = a.as_role("manager").post(f"/api/v1/orders/{o['id']}/void", {
        "version": o["version"], "product_id": a.product_id("SAI"), "line_id": o["lines"][1]["line_id"], "quantity": 1,
        "reason_code": "CUSTOMER_CHANGED"}, headers={"Idempotency-Key": "combo-void-1"})
    o = ok(r, 201)["order"]
    # One combo of the two is left; the coffee of the other costs its own price, and the kitchen still has it.
    assert owed(a, o) == 400 + 250
    assert sorted((x["quantity"], x["sent_quantity"], bool(x["combo"])) for x in o["lines"]) == [(1, 1, False), (1, 1, True), (1, 1, True)]
    ok(cash(a, o, 650), 201)
    assert right(a)


# ------------------------------------------------------------------ money back


@pytest.mark.parametrize("order", [(1, 2), (2, 1)])
def test_a_part_is_refunded_at_what_was_paid_for_it(a, order):
    a.open_drawer()
    combo = make(a)
    sale = ok(a.post("/api/v1/sales/cash", {"register_id": a.register_id("R1"), "tendered_cents": 1200, "lines": [
        part(a, "KOHV", combo, qty=3), part(a, "SAI", combo, qty=3)]}, headers={"Idempotency-Key": "combo-ref-1"}), 201)
    each = {1: 223, 2: 177}
    for n, line in enumerate(order):
        r = a.as_role("manager").refund(sale["id"], [(line, 1)], key=f"combo-back-{n}-{line}")
        assert r.status_code == 201 and r.json()["total_cents"] == each[line]
    r = a.as_role("manager").refund(sale["id"], [(1, 2), (2, 2)], key="combo-back-rest")
    assert r.json()["total_cents"] == 800
    assert right(a)


# ------------------------------------------------------------------ at once, and proof


def test_two_people_approve_at_once_and_a_press_twice(a):
    v = ok(propose(a), 201)["version_id"]
    with ThreadPoolExecutor(2) as pool:
        got = sorted(pool.map(lambda who: a.as_role("manager", cashier=who).post(
            f"/api/v1/catalog/combos/versions/{v}/approve", {}).status_code, ("teine", "kolmas")))
    assert got == [200, 409]
    a.open_drawer()
    combo = ok(a.get("/api/v1/combos"))[0]["id"]
    body = {"register_id": a.register_id("R1"), "tendered_cents": 400, "lines": [part(a, "KOHV", combo), part(a, "SAI", combo)]}
    with ThreadPoolExecutor(2) as pool:
        got = list(pool.map(lambda _: a.post("/api/v1/sales/cash", body, headers={"Idempotency-Key": "combo-twice-1"}), range(2)))
    assert len({r.json()["id"] for r in got}) == 1


@pytest.mark.parametrize("change", ["combo_off_cents", "price", "four_eyes"])
def test_the_daily_check_finds_a_combo_that_does_not_add_up(a, change):
    a.open_drawer()
    combo = make(a)
    ok(a.post("/api/v1/sales/cash", {"register_id": a.register_id("R1"), "tendered_cents": 400, "lines": [
        part(a, "KOHV", combo), part(a, "SAI", combo)]}, headers={"Idempotency-Key": "combo-proof-1"}), 201)
    assert right(a)
    with office(a) as s:
        v = s.scalar(select(ComboVersion))
        if change == "combo_off_cents":
            for no, by in ((1, 1), (2, -1)):                                              # a cent from one to the other: the total holds
                s.execute(text("UPDATE sale_lines SET combo_off_cents = combo_off_cents + :by, discount_cents = discount_cents + :by, "
                               "gross_cents = gross_cents - :by, net_cents = net_cents - :by WHERE line_no = :no"), {"by": by, "no": no})
        elif change == "price":
            v.price_cents = 390
        else:
            v.decided_by = v.created_by
    assert not right(a)


def test_the_office_form_offers_only_what_a_combo_can_hold(m):  # noqa: F811
    """Every offered product passes the check of the proposal; one that takes no discount or is sold by its variants does not come."""
    limit(m, "SAI", 0)
    got = m.get("/api/v1/catalog/combos/choices").json()
    ids = {p["id"]: p for p in got["goods"]}
    assert m.product_id("SAI") not in ids and ids[m.product_id("KOHV")]["price_cents"] == 250
    assert all(p["yours"] for p in got["places"])
    limit(m, "SAI", 100)
    r = m.as_role("manager").post(f"/api/v1/catalog/products/{m.product_id('KOHV')}/variants", {"label": "kaerapiim", "base_price_cents": 290})
    assert r.status_code == 201, r.text
    ids = {p["id"] for p in m.get("/api/v1/catalog/combos/choices").json()["goods"]}
    assert m.product_id("SAI") in ids and m.product_id("KOHV") not in ids
    r = propose(m)
    assert r.status_code == 422 and "choose one of its variants" in r.text


def test_every_refusal_is_said_in_estonian_in_the_office():
    """The form knows a refusal by its words: a new one, or a changed one, fails here and not before the person."""
    import re

    from test_office_forms import ROOT, _refusals
    said = re.findall(r"^  \[/(.+?)/, \(", (ROOT / "static/office/office-combos.mjs").read_text(encoding="utf-8"), re.M)
    till = ("two combos under", "the combo costs more", "the lines of a combo go", "this combo is not", "the combo 7 has changed", "a product that takes no discount is not")
    server = [(n, w) for n, w in _refusals("combos.py") if not w.startswith(till)]
    assert len(server) > 10
    assert [x for x in server if not any(re.search(r, x[1]) for r in said)] == []
    assert [r for r in said if not any(re.search(r, w) for _, w in server)] == []


def test_the_leftover_cent_does_not_depend_on_the_order_of_the_lines():
    """A bill, a receipt and a late upload list the lines differently; the cent stays on the same product."""
    assert combos.shares([(7, 250), (9, 250)], 499) == [1, 0]
    assert combos.shares([(9, 250), (7, 250)], 499) == [0, 1]
    assert combos.shares([(9, 199), (7, 250), (8, 250)], 598) == combos.shares([(8, 250), (9, 199), (7, 250)], 598)[1:] + combos.shares([(8, 250), (9, 199), (7, 250)], 598)[:1]
