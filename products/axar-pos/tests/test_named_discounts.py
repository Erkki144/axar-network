"""Which products take a discount and how much, and the discounts set in OFFICE and chosen at the till (owner 30.12).
Kohv 2,50 and Saiake 1,99. Every cent is written out. SQLite and PostgreSQL (RLS)."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from test_bill_discount import cash, counter, off, pcts, settings  # noqa: F401 - fixture
from test_auth import open_drawer, shop, world  # noqa: F401 - fixtures
from test_bill_same_item_twice import ok, open_order, split
from test_discount_approval import table_bill
from test_discounts import discount, m  # noqa: F401 - fixture
from test_payments import bill, open_bill
from test_table_transfer import merge


def card(c, sku):
    return ok(c.get(f"/api/v1/catalog/products/{c.product_id(sku)}"))


def limit(c, sku, pct):
    p = card(c, sku)
    return ok(c.put(f"/api/v1/catalog/products/{p['id']}", {"version": p["version"], "discount_max_pct": pct}))


def make(c, name="Tudeng", pct=10, **kw):
    return c.post("/api/v1/catalog/discounts", {"name": name, "pct": pct, **kw})


def named(c, o, d, pct=None, sku=None, **kw):
    path = f"/api/v1/orders/{o['id']}" + (f"/lines/{c.product_id(sku)}" if sku else "") + "/discount"
    return c.put(path, {"version": o["version"], "pct": pct or d["pct"], "discount_id": d["id"], **kw})


def total(c, o):
    return bill(c, o["id"])["total_cents"]


def names(o):
    return [x["discount_name"] for x in o["lines"]]


# ------------------------------------------------------------ what a product takes


def test_a_product_that_takes_no_discount(a):
    a.open_drawer()
    limit(a, "SAI", 0)
    assert {p["sku"]: p["discount_max_pct"] for p in ok(a.get("/api/v1/products"))}["SAI"] == 0
    o = open_bill(a, [("KOHV", 1), ("SAI", 1)])
    r = discount(a, o, "SAI", 5)
    assert (r.status_code, r.json()["error"]) == (422, "discount_refused")
    assert discount(a, o, "SAI", 100, reason="COMPLAINT").status_code == 422          # nor on the house
    o = ok(off(a, o, 10))                                                           # the whole bill passes it by
    assert pcts(o) == [10, None] and bill(a, o["id"])["total_cents"] == 225 + 199


def test_a_product_that_takes_a_small_discount_gets_no_more(a):
    a.open_drawer()
    limit(a, "SAI", 5)
    o = open_bill(a, [("KOHV", 1), ("SAI", 1)])
    assert discount(a, o, "SAI", 6).status_code == 422
    o = ok(off(a, o, 50))
    assert pcts(o) == [50, 5] and bill(a, o["id"])["total_cents"] == 125 + 189       # 1,99 - 0,10


def test_nothing_on_the_bill_takes_a_discount(a):
    a.open_drawer()
    limit(a, "SAI", 0)
    r = off(a, counter(a, [("SAI", 1)]), 10)
    assert (r.status_code, r.json()["error"]) == (422, "discount_refused")


def test_the_group_says_it_and_the_product_may_say_otherwise(a):
    g = ok(a.post("/api/v1/catalog/groups", {"name": "Kange", "discount_max_pct": 0}), 201)
    sub = ok(a.post("/api/v1/catalog/groups", {"name": "Viin", "parent_id": g["id"]}), 201)
    p = card(a, "KOHV")
    ok(a.put(f"/api/v1/catalog/products/{p['id']}", {"version": p["version"], "group_id": sub["id"]}))

    def seen():
        return {x["sku"]: x["discount_max_pct"] for x in ok(a.get("/api/v1/products"))}["KOHV"]
    assert seen() == 0
    limit(a, "KOHV", 20)
    assert seen() == 20
    limit(a, "KOHV", None)
    assert seen() == 0
    # An older office page saves the group without the word: it stays.
    ok(a.put(f"/api/v1/catalog/groups/{g['id']}", {"name": "Kanged"}))
    assert seen() == 0
    ok(a.put(f"/api/v1/catalog/groups/{g['id']}", {"name": "Kanged", "discount_max_pct": None}))
    assert seen() == 100


def test_a_variant_follows_its_product(a, app):
    pid = a.product_id("KOHV")
    v = ok(a.post(f"/api/v1/catalog/products/{pid}/variants", {"label": "suur", "base_price_cents": 300}), 201)["product"]
    limit(a, "KOHV", 0)
    seen = {x["id"]: x["discount_max_pct"] for x in ok(a.get("/api/v1/products"))}
    assert seen.get(v["id"], 0) == 0
    from axar_pos import discounts
    from axar_pos.models import Product
    with app.state.session_factory() as s:
        assert discounts.Limits(s, "t-a").of(s.get(Product, v["id"])) == 0


def test_a_paid_extra_that_takes_no_discount_keeps_its_price(a):
    a.open_drawer()
    r = ok(a.post(f"/api/v1/catalog/products/{a.product_id('KOHV')}/extras", {"extra_id": a.product_id("SAI")}), 201)
    assert r["price_draft"] is None
    limit(a, "SAI", 0)
    o = open_bill(a, [("KOHV", 1)])
    o = ok(a.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "lines": [
        {"product_id": a.product_id("KOHV"), "quantity": 2, "line_id": o["lines"][0]["line_id"], "extras": [a.product_id("SAI")]}]}))
    o = ok(off(a, o, 10))
    assert bill(a, o["id"])["total_cents"] == 450 + 398                              # Saiake on it costs what it costs
    # Extras put on the discounted line afterwards follow the same rule.
    limit(a, "SAI", None)
    o = ok(a.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "lines": [
        {"product_id": a.product_id("KOHV"), "quantity": 2, "line_id": o["lines"][0]["line_id"], "extras": []}]}))
    limit(a, "SAI", 0)
    o = ok(a.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "lines": [
        {"product_id": a.product_id("KOHV"), "quantity": 2, "line_id": o["lines"][0]["line_id"], "extras": [a.product_id("SAI")]}]}))
    assert bill(a, o["id"])["total_cents"] == 450 + 398
    q = ok(a.post("/api/v1/sales/quote", {"order_id": o["id"], "lines": [
        {"product_id": a.product_id("KOHV"), "quantity": 2, "extras": [a.product_id("SAI")], "discount_pct": 10, "discount_reason": "STAFF"}]}))
    assert q["total_cents"] == 848                                                    # the till shows what will be asked


# --------------------------------------------------------- the discounts of the company


def test_a_discount_set_in_office_is_chosen_at_the_till(a):
    a.open_drawer()
    d = ok(make(a, "Tudeng", 20, reason_code="REGULAR"), 201)
    [seen] = ok(a.get("/api/v1/discounts"))
    assert (seen["id"], seen["name"], seen["pct"], seen["up_to"], seen["needs_manager"], seen["product_ids"]) == (
        d["id"], "Tudeng", 20, False, False, None)
    o = ok(named(a, open_bill(a, [("KOHV", 1), ("SAI", 1)]), d, sku="KOHV"))
    assert (pcts(o), names(o)) == ([20, None], ["Tudeng", None])
    o = ok(named(a, o, d))
    assert (pcts(o), names(o)) == ([20, 20], ["Tudeng", "Tudeng"])


def test_the_name_stands_on_the_receipt(a):
    a.open_drawer()
    d = ok(make(a, "Tudeng", 10), 201)
    sale = ok(cash(a, ok(named(a, counter(a, [("KOHV", 1)]), d)), 500), 201)
    assert [x["gross_cents"] for x in sale["lines"]] == [225]
    text = a.get(f"/api/v1/sales/{sale['id']}/receipt.txt").text
    assert "Soodustus 10% Tudeng" in text and "kampaania" not in text


def test_a_discount_for_some_products_leaves_the_others_as_they_are(a):
    a.open_drawer()
    d = ok(make(a, "Kohvitund", 30, everything=False, product_ids=[a.product_id("KOHV")]), 201)
    [seen] = ok(a.get("/api/v1/discounts"))
    assert seen["product_ids"] == [a.product_id("KOHV")]
    o = open_bill(a, [("KOHV", 1), ("SAI", 1)])
    assert named(a, o, d, sku="SAI").status_code == 422
    o = ok(discount(a, o, "SAI", 5))
    o = ok(named(a, o, d))
    assert pcts(o) == [30, 5]                                                        # Saiake keeps its own
    assert named(a, counter(a, [("SAI", 1)]), d).json()["error"] == "discount_refused"


def test_a_discount_for_a_group_holds_for_its_subgroups_and_later_products(a):
    g = ok(a.post("/api/v1/catalog/groups", {"name": "Joogid"}), 201)
    sub = ok(a.post("/api/v1/catalog/groups", {"name": "Kuumad", "parent_id": g["id"]}), 201)
    ok(make(a, "Jook", 15, everything=False, group_ids=[g["id"]]), 201)
    assert ok(a.get("/api/v1/discounts"))[0]["product_ids"] == []
    p = card(a, "KOHV")
    ok(a.put(f"/api/v1/catalog/products/{p['id']}", {"version": p["version"], "group_id": sub["id"]}))
    assert ok(a.get("/api/v1/discounts"))[0]["product_ids"] == [p["id"]]


def test_up_to_lets_the_till_choose_and_no_more(a):
    a.open_drawer()
    d = ok(make(a, "Sõber", 30, up_to=True), 201)
    o = open_bill(a, [("KOHV", 1)])
    assert named(a, o, d, pct=31, sku="KOHV").status_code == 422
    o = ok(named(a, o, d, pct=15, sku="KOHV"))
    assert pcts(o) == [15]
    fixed = ok(make(a, "Kindel", 10), 201)
    assert named(a, o, fixed, pct=9, sku="KOHV").status_code == 422


def test_what_office_refuses(a, b):
    assert make(a, "", 10).status_code == 422
    assert make(a, "Null", 0).status_code == 422
    assert make(a, "Palju", 101).status_code == 422
    d = ok(make(a, "Tudeng", 10), 201)
    assert make(a, " tudeng ", 20).status_code == 409                                # the till shows the name only
    assert make(a, "Tühi", 10, everything=False).status_code == 422                   # for no product at all
    assert make(a, "Võõras", 10, everything=False, product_ids=[ok(b.get("/api/v1/products"))[0]["id"]]).status_code == 404
    assert ok(b.get("/api/v1/discounts")) == [] and b.put(f"/api/v1/catalog/discounts/{d['id']}", {"name": "X", "pct": 1}).status_code == 404


def test_the_name_and_the_money_go_with_the_goods_when_a_bill_is_split_and_joined(a, app):
    """3 × 2.50 at 10 % off is 6.75. One goes to another table and comes back: 2.25 + 4.50, and 6.75 again."""
    a.open_drawer()
    d = ok(make(a, "Tudeng", 10), 201)
    o = ok(named(a, open_bill(a, [("KOHV", 3), ("SAI", 1)]), d, sku="KOHV"))
    assert total(a, o) == 675 + 199
    src = ok(split(a, o, "A2", [{"product_id": a.product_id("KOHV"), "quantity": 1}]))
    there = open_order(a, "A2")
    assert (names(there), total(a, there), total(a, src)) == (["Tudeng"], 225, 450 + 199)
    back = ok(merge(a, there, src))
    assert sorted(names(back), key=str) == [None, "Tudeng"] and total(a, back) == 675 + 199


def test_another_discount_on_the_other_bill_is_never_blended(a):
    """The same coffee with „Tudeng“ and with „Personal“: each keeps the name and the money it was given."""
    a.open_drawer()
    one, two = ok(make(a, "Tudeng", 10), 201), ok(make(a, "Personal", 20, reason_code="STAFF"), 201)
    x = ok(named(a, open_bill(a, [("KOHV", 1)], table="A1"), one))
    y = ok(named(a, open_bill(a, [("KOHV", 1)], table="A2"), two))
    r = merge(a, x, y)
    if r.status_code == 200:
        got = r.json()
        assert sorted(names(got)) == ["Personal", "Tudeng"] and total(a, got) == 225 + 200
    else:                                                                            # refused, and nothing has moved
        assert r.status_code in (409, 422) and "discount" in r.text
        assert [total(a, o) for o in (x, y)] == [225, 200]


def test_a_refund_returns_what_was_paid_under_the_name(a, m, app):  # noqa: F811
    """2 × 1.99 at 15 % off is 3.38: the two halves are 1.69 and 1.69, and there is no third."""
    a.open_drawer()
    d = ok(make(a, "Hooaeg", 15), 201)
    sale = ok(cash(a, ok(named(a, counter(a, [("SAI", 2)]), d)), 500), 201)
    paid = sale["total_cents"]
    first, rest = m.refund(sale["id"], [(1, 1)]), m.refund(sale["id"], [(1, 1)])
    assert (first.status_code, rest.status_code) == (201, 201), first.text + rest.text
    assert first.json()["total_cents"] + rest.json()["total_cents"] == paid == 338
    assert m.refund(sale["id"], [(1, 1)]).status_code != 201


def test_two_tills_give_a_different_discount_at_once(a):
    """Both saw the same bill: one is written, the other is told that the bill has changed. Never both, never a mix."""
    a.open_drawer()
    ds = [ok(make(a, n, p), 201) for n, p in (("Tudeng", 10), ("Personal", 20))]
    o = open_bill(a, [("KOHV", 1), ("SAI", 1)])
    with ThreadPoolExecutor(2) as pool:
        got = list(pool.map(lambda d: named(a, o, d), ds))
    assert sorted(r.status_code for r in got) == [200, 409], [r.text for r in got]
    now = ok(a.get(f"/api/v1/orders/{o['id']}"))
    assert len(set(names(now))) == 1 and pcts(now) in ([10, 10], [20, 20])


def test_a_discount_taken_out_of_use(a):
    a.open_drawer()
    d = ok(make(a, "Tudeng", 10), 201)
    o = ok(named(a, open_bill(a, [("KOHV", 1)]), d))
    ok(a.put(f"/api/v1/catalog/discounts/{d['id']}", {"name": "Tudeng", "pct": 10, "active": False}))
    assert ok(a.get("/api/v1/discounts")) == []
    assert [x["active"] for x in ok(a.get("/api/v1/catalog/discounts"))] == [False]
    assert names(ok(a.get(f"/api/v1/orders/{o['id']}"))) == ["Tudeng"]                # what was given stays
    assert named(a, ok(a.get(f"/api/v1/orders/{o['id']}")), d).json()["error"] == "discount_refused"


def test_the_quote_of_a_counter_sale_shows_what_each_product_gets(a):
    limit(a, "SAI", 0)
    d = ok(make(a, "Tudeng", 10), 201)
    body = {"lines": [{"product_id": a.product_id(x), "quantity": 1} for x in ("KOHV", "SAI")]}
    q = ok(a.post("/api/v1/sales/quote", {**body, "discount": {"pct": 10, "discount_id": d["id"]}}))
    assert ([x["discount_pct"] for x in q["lines"]], q["total_cents"]) == ([10, None], 225 + 199)
    q = ok(a.post("/api/v1/sales/quote", {**body, "discount": {"pct": 50, "reason_code": "STAFF"}}))
    assert q["total_cents"] == 125 + 199
    ok(a.put(f"/api/v1/catalog/discounts/{d['id']}", {"name": "Tudeng", "pct": 10, "active": False}))
    r = a.post("/api/v1/sales/quote", {**body, "discount": {"pct": 10, "discount_id": d["id"]}})
    assert r.json()["error"] == "discount_refused"


# ------------------------------------------------------------------ who may


def test_who_gives_which(shop):
    """The free limit is 10 %. OFFICE may let the seller give more by name, or ask a manager for less."""
    adm, seller = shop["adm"], shop["till"]
    free = ok(make(adm, "Töötaja", 30, reason_code="STAFF"), 201)
    asks = ok(make(adm, "Sõber", 5, needs_manager=True), 201)
    assert make(seller, "Mina", 90).status_code in (401, 403)
    assert {x["name"]: x["needs_manager"] for x in ok(seller.get("/api/v1/discounts"))} == {"Töötaja": False, "Sõber": True}
    o, _pid = table_bill(shop)
    path = f"/api/v1/orders/{o['id']}/discount"
    o = ok(seller.put(path, {"version": o["version"], "pct": 30, "discount_id": free["id"]}))
    want = {"version": o["version"], "pct": 5, "discount_id": asks["id"]}
    assert seller.put(path, want).status_code == 403
    word = {"X-Approval-Id": ok(seller.post("/api/v1/auth/approvals", {
        "action": "bill_discount", "approver_id": shop["manager"], "pin": "7351", "request": {"order_id": o["id"], **want}}), 201)["approval_id"]}
    # The manager's word is for this discount, not for another one.
    assert seller.put(path, {"version": o["version"], "pct": 50, "reason_code": "PROMO"}, word).status_code == 403
    o = ok(seller.put(path, want, word))
    assert names(o) == ["Sõber"] * len(o["lines"])


# ------------------------------------------------------------ a counter line with its own (owner 30.12)


def quoted(c, rows, whole=None):
    """rows: (sku, quantity, own); the sums the till shows, line by line."""
    r = c.post("/api/v1/sales/quote", {"register_id": c.register_id(), "lines": [
        {"product_id": c.product_id(sku), "quantity": q, **({"own": own} if own else {})} for sku, q, own in rows],
        **({"discount": whole} if whole else {})})
    return [x["gross_cents"] for x in ok(r)["lines"]] if r.status_code == 200 else (r.status_code, r.json()["error"])


def test_the_counter_sees_what_the_bill_will_say(a):
    a.open_drawer()
    ten, half = {"pct": 10, "reason_code": "STAFF"}, {"pct": 50, "reason_code": "COMPLAINT"}
    assert quoted(a, [("KOHV", 2, half), ("SAI", 1, None)]) == [250, 199]
    assert quoted(a, [("KOHV", 2, half), ("SAI", 1, None)], ten) == [250, 179]           # its own in place of the sale's
    assert quoted(a, [("KOHV", 2, {"pct": None}), ("SAI", 1, None)], ten) == [500, 179]  # this one goes without
    o = ok(off(a, counter(a, [("KOHV", 2), ("SAI", 1)]), 10))
    o = ok(a.put(f"/api/v1/orders/{o['id']}/lines/{a.product_id('KOHV')}/discount", {"version": o["version"], **half}))
    assert (pcts(o), total(a, o)) == ([50, 10], 429)
    o = ok(a.put(f"/api/v1/orders/{o['id']}/lines/{a.product_id('KOHV')}/discount", {"version": o["version"], "pct": None}))
    assert (pcts(o), total(a, o)) == ([None, 10], 679)


def test_a_line_asking_too_much_is_refused_before_paying(a):
    limit(a, "SAI", 20)
    d = ok(make(a, "Kohvipäev", 30, everything=False, product_ids=[a.product_id("KOHV")]), 201)
    ask = {"pct": 30, "discount_id": d["id"]}
    assert quoted(a, [("KOHV", 1, ask), ("SAI", 1, None)]) == [175, 199]
    assert quoted(a, [("KOHV", 1, None), ("SAI", 1, ask)]) == (422, "discount_refused")
    assert quoted(a, [("SAI", 1, {"pct": 21, "reason_code": "STAFF"})]) == (422, "discount_refused")
    assert quoted(a, [("SAI", 1, {"pct": 20, "reason_code": "STAFF"})]) == [159]
    ok(a.put(f"/api/v1/catalog/discounts/{d['id']}", {"name": d["name"], "pct": 30, "active": False}))
    assert quoted(a, [("KOHV", 1, ask)]) == (422, "discount_refused")

