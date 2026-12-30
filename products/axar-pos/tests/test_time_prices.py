"""Time prices (owner 30.12, docs/AJAHINNAD_K7.md). Kohv costs 2,50; on weekdays 11.00-14.00 it costs 1,90. Every cent
and every minute is written out. The tills' clock starts on Tuesday 10.03.2026, 12.00 in Tallinn (10.00 UTC)."""

import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select, update
from test_bill_same_item_twice import ok, open_order, split
from test_combos import back, make, owed
from test_discounts import m  # noqa: F401 - fixture
from test_payments import pay
from test_table_transfer import merge

from axar_pos import reconcile, time_prices
from axar_pos.models import Location, OrderLine, Product, SaleLine, TimePrice

WEEKDAYS, H = 31, 60


@pytest.fixture
def a(a, app):  # noqa: F811
    a.app = app
    return a


def at(clock, text):
    """The clock in Tallinn: "10.03 13:59" in winter time."""
    clock.at = datetime.strptime(f"2026.{text}", "%Y.%d.%m %H:%M").replace(tzinfo=timezone(timedelta(hours=2))).astimezone(timezone.utc)


def ask(c, sku="KOHV", cents=190, days=WEEKDAYS, frm=11 * H, to=14 * H, who="esimene", role="manager", **kw):
    return c.as_role(role, cashier=who).post(f"/api/v1/pricing/products/{c.product_id(sku)}/time-prices", {
        "price_cents": cents, "days": days, "from_minute": frm, "to_minute": to, **kw})


def step(c, tid, what="approve", who="teine", role="manager"):
    return c.as_role(role, cashier=who).post(f"/api/v1/pricing/time-prices/{tid}/{what}", {})


def on_sale(c, *args, **kw):
    r = ask(c, *args, **kw)
    assert r.status_code == 201, r.text
    assert step(c, r.json()["id"]).status_code == 200
    return r.json()["id"]


@pytest.fixture
def lunch(a, clock):
    at(clock, "10.03 09:00")
    return on_sale(a)


def price(c, sku="KOHV"):
    return next(p for p in c.get(f"/api/v1/products?register_id={c.register_id()}").json() if p["sku"] == sku)


def put(c, o, *lines):
    return c.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "lines": list(lines)})


def line(c, sku="KOHV", qty=1, **kw):
    return {"product_id": c.product_id(sku), "quantity": qty, **kw}


def sums(o):
    return sorted((x["held_price_cents"], x["quantity"], x["at_time_price"]) for x in o["lines"])


def broken(c):
    with c.app.state.session_factory() as s:
        return [x["check"] for x in reconcile.check(s, "t-a")["checks"] if x["status"] == "fail"]


def cash(c, sku="KOHV", qty=1, tendered=2000, key=None, **kw):
    return c.post("/api/v1/sales/cash", {"register_id": c.register_id(), "lines": [line(c, sku, qty)], "tendered_cents": tendered, **kw},
                  headers={"Idempotency-Key": key or str(uuid.uuid4())})


# ------------------------------------------------------------------ the clock


@pytest.mark.parametrize("when, cents, until", [
    ("10.03 10:59", 250, None), ("10.03 11:00", 190, "14.00"), ("10.03 13:59", 190, "14.00"), ("10.03 14:00", 250, None),
    ("14.03 12:00", 250, None), ("13.03 12:00", 190, "14.00")])
def test_the_till_the_quote_and_the_sale_agree_to_the_minute(a, clock, lunch, when, cents, until):
    a.open_drawer()
    at(clock, when)
    p = price(a)
    assert (p["price_cents"], p["price_until"], p["at_time_price"]) == (cents, until, until is not None)
    assert a.post("/api/v1/sales/quote", {"lines": [line(a, qty=2)], "register_id": a.register_id()}).json()["total_cents"] == 2 * cents
    assert cash(a, qty=2).json()["total_cents"] == 2 * cents
    assert broken(a) == []


@pytest.mark.parametrize("when, seconds", [("10.03 10:59", 60), ("10.03 11:00", 3 * 3600), ("10.03 14:00", 21 * 3600), ("13.03 14:00", 69 * 3600)])
def test_the_till_hears_when_the_price_changes_next(a, clock, lunch, when, seconds):
    at(clock, when)
    assert price(a)["price_changes_in_s"] == seconds and price(a, "SAI")["price_changes_in_s"] is None


def row(**kw):
    return SimpleNamespace(**{"days": 127, "from_minute": 11 * H, "to_minute": 14 * H, "first_day": None, "last_day": None,
                              "timezone": "Europe/Tallinn", **kw})


def held(v, start, hours, step_min=30):
    """The half hours of UTC in which it holds."""
    t = datetime.fromisoformat(start).replace(tzinfo=timezone.utc)
    return [f"{x:%H:%M}" for x in (t + timedelta(minutes=step_min * i) for i in range(hours * 60 // step_min)) if time_prices.window(v, x)]


def test_past_midnight_belongs_to_the_day_it_starts_on():
    friday = row(days=1 << 4, from_minute=22 * H, to_minute=2 * H)            # 13.03 is a Friday; 22.00 = 20.00 UTC
    assert held(friday, "2026-03-13T18:00", 8, 60) == ["20:00", "21:00", "22:00", "23:00"]
    assert held(friday, "2026-03-12T18:00", 8, 60) == [] == held(friday, "2026-03-14T18:00", 8, 60)


def test_the_two_nights_the_clock_is_moved():
    # 29.03: 03.00 jumps to 04.00 at 01.00 UTC. 25.10: 04.00 goes back to 03.00 at 01.00 UTC.
    night = row(from_minute=2 * H, to_minute=5 * H)
    assert held(night, "2026-03-28T23:00", 5) == ["00:00", "00:30", "01:00", "01:30"]                       # two hours, not three
    assert held(night, "2026-10-24T22:00", 6) == ["23:00", "23:30", "00:00", "00:30", "01:00", "01:30", "02:00", "02:30"]     # four
    assert held(row(from_minute=2 * H, to_minute=3 * H + 30), "2026-10-24T22:00", 6) == ["23:00", "23:30", "00:00", "00:30", "01:00"]     # never off and on
    assert held(row(from_minute=3 * H + 30, to_minute=5 * H), "2026-03-28T23:00", 5) == ["01:00", "01:30"]       # 03.30 does not come: from 04.00


def test_dates_and_the_day_to_its_end():
    v = row(from_minute=0, to_minute=24 * H, first_day=date(2026, 3, 10), last_day=date(2026, 3, 11))
    assert [bool(time_prices.window(v, datetime(2026, 3, d, h, tzinfo=timezone.utc))) for d, h in ((9, 21), (9, 22), (11, 21), (11, 22))] == [False, True, True, False]


@pytest.mark.parametrize("a_, b_, want", [
    ({}, {"from_minute": 14 * H, "to_minute": 16 * H}, False), ({}, {"from_minute": 13 * H + 59, "to_minute": 16 * H}, True),
    ({"days": 1}, {"days": 2}, False), ({"days": 1, "from_minute": 22 * H, "to_minute": 2 * H}, {"days": 2, "from_minute": 1 * H, "to_minute": 3 * H}, True),
    ({"days": 1, "from_minute": 22 * H, "to_minute": 2 * H}, {"days": 2, "from_minute": 2 * H, "to_minute": 3 * H}, False),
    ({"days": 64, "from_minute": 22 * H, "to_minute": 2 * H}, {"days": 1, "from_minute": 0, "to_minute": H}, True),      # Sunday night and Monday
    ({"last_day": date(2026, 3, 10)}, {"first_day": date(2026, 3, 11)}, False), ({"last_day": date(2026, 3, 11)}, {"first_day": date(2026, 3, 11)}, True),
    ({"days": 1, "last_day": date(2026, 3, 15)}, {"days": 1, "first_day": date(2026, 3, 10)}, False),             # no Monday in 10.-15.03
    ({"days": 1, "last_day": date(2026, 3, 10)}, {"days": 1}, True)])
def test_overlap(a_, b_, want):
    assert time_prices.overlap(row(**a_), row(**b_)) is want and time_prices.overlap(row(**b_), row(**a_)) is want


# ------------------------------------------------------------------ a table's bill


def test_a_table_pays_the_price_of_the_moment_it_ordered(a, clock, lunch):
    a.open_drawer()
    at(clock, "10.03 13:50")
    o = ok(put(a, open_order(a, "A1"), line(a)))
    at(clock, "10.03 14:30")
    o = ok(put(a, o, line(a, qty=3, line_id=o["lines"][0]["line_id"])))        # one press of "+" twice, now at the usual price
    assert sums(o) == [(190, 1, True), (250, 2, False)] and owed(a, o) == 190 + 500
    o = ok(put(a, o, *[{**x, "quantity": x["quantity"] + 1} for x in back(o)]))
    assert sums(o) == [(190, 1, True), (250, 4, False)]                           # joins the line that has the price of now
    q = a.post("/api/v1/sales/quote", {"order_id": o["id"], "register_id": a.register_id(), "lines": [
        {"product_id": x["product_id"], "quantity": x["quantity"], "line_id": x["line_id"]} for x in o["lines"]]}).json()
    assert q["total_cents"] == owed(a, o) == 190 + 1000
    at(clock, "10.03 15:00")
    assert pay(a, o["id"], "card", 1190, 1190).status_code == 201 and broken(a) == []


def test_and_the_other_way_round(a, clock, lunch):
    a.open_drawer()
    at(clock, "10.03 10:50")
    o = ok(put(a, open_order(a, "A1"), line(a, qty=2)))
    at(clock, "10.03 11:10")
    assert owed(a, o) == 500
    o = ok(put(a, o, line(a, qty=3, line_id=o["lines"][0]["line_id"])))
    assert sums(o) == [(190, 1, True), (250, 2, False)]
    at(clock, "11.03 09:00")
    o = ok(put(a, o, *back(o), line(a, note="kuum")))                           # after lunch: the usual price it already has
    assert sums(o)[1:] == [(250, 1, False), (250, 2, False)]
    r = put(a, o, *back(o), line(a, note="kuum"))
    assert r.status_code == 422 and "twice" in r.text
    assert pay(a, o["id"], "card", 940, 940).status_code == 201 and broken(a) == []


def test_two_prices_split_and_merge_and_come_back(a, clock, lunch):
    a.open_drawer()
    at(clock, "10.03 13:50")
    one = ok(put(a, open_order(a, "A1"), line(a, qty=2)))
    at(clock, "10.03 14:10")
    two = ok(put(a, open_order(a, "A2"), line(a, qty=2)))
    assert split(a, one, "A2", [{"product_id": a.product_id("KOHV"), "quantity": 1, "line_id": one["lines"][0]["line_id"]}]).status_code == 200
    get = lambda o: a.get(f"/api/v1/orders/{o['id']}").json()        # noqa: E731
    one, two = get(one), get(two)
    assert (sums(one), sums(two)) == ([(190, 1, True)], [(190, 1, True), (250, 2, False)])
    assert merge(a, one, two).status_code == 200
    two = get(two)
    assert sums(two) == [(190, 2, True), (250, 2, False)] and owed(a, two) == 880
    assert pay(a, two["id"], "card", 880, 880).status_code == 201 and broken(a) == []
    [sale] = a.get("/api/v1/sales").json()
    r = a.as_role("manager").post(f"/api/v1/sales/{sale['id']}/refunds", {"register_id": a.register_id(), "reason": "klient tagastas", "lines": [
        {"line_no": ln["line_no"], "quantity": 1} for ln in sale["lines"] if ln["unit_price_cents"] == 190]},
        headers={"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text
    assert "190" in str(r.json()) and broken(a) == []


def test_a_note_does_not_change_what_was_ordered_then(a, clock, lunch):
    """Two coffees ordered at lunch; after it one of them gets a note, and loses it again."""
    at(clock, "10.03 13:50")
    o = ok(put(a, open_order(a, "A1"), line(a, qty=2)))
    at(clock, "10.03 14:30")
    o = ok(put(a, o, line(a, line_id=o["lines"][0]["line_id"]), line(a, note="kuum")))
    assert sums(o) == [(190, 1, True), (190, 1, True)] and owed(a, o) == 380
    plain = next(x for x in o["lines"] if not x["note"])
    o = ok(put(a, o, line(a, qty=2, line_id=plain["line_id"])))                     # the noted one joins its like
    assert sums(o) == [(190, 2, True)]
    o = ok(put(a, o, line(a, qty=2, line_id=plain["line_id"]), line(a, note="kuum")))        # and a third one is a new order
    assert sums(o) == [(190, 2, True), (250, 1, False)]
    at(clock, "11.03 11:30")
    late = next(x for x in o["lines"] if x["note"])                                 # during the next lunch: still what it was
    o = ok(put(a, o, line(a, qty=2, line_id=plain["line_id"]), line(a, note="külm")))
    assert late["held_price_cents"] == 250 and sums(o) == [(190, 2, True), (250, 1, False)]


# ------------------------------------------------------------------ the counter


def test_an_older_sum_takes_no_money_at_the_counter(a, clock, lunch):
    a.open_drawer()
    at(clock, "10.03 14:00")
    r = cash(a, expected_total_cents=190)
    assert (r.status_code, r.json()["error"]) == (409, "price_changed") and a.get("/api/v1/sales").json() == []
    key = str(uuid.uuid4())
    assert cash(a, expected_total_cents=250, key=key).status_code == 201
    at(clock, "11.03 12:00")
    assert cash(a, expected_total_cents=250, key=key).json()["total_cents"] == 250                        # a repeat is the same sale
    assert len(a.get("/api/v1/sales").json() + a.get("/api/v1/sales?business_date=2026-03-10").json()) >= 1 and broken(a) == []


@pytest.mark.parametrize("before, after, cents", [("10.03 13:59", "10.03 14:00", 250), ("10.03 10:59", "10.03 11:00", 190)])
def test_a_counter_bill_is_written_again_first(a, clock, lunch, before, after, cents):
    a.open_drawer()
    at(clock, before)
    e = a.post(f"/api/v1/registers/{a.register_id()}/express-order", {}).json()
    o = ok(put(a, e, line(a)))
    was = owed(a, o)
    at(clock, after)
    for how in ("card", "cash"):
        r = pay(a, o["id"], how, was, was)
        assert (r.status_code, r.json()["error"]) == (409, "price_changed"), r.text
    r = a.post(f"/api/v1/orders/{o['id']}/pay-cash", {"version": o["version"], "register_id": a.register_id(), "tendered_cents": 1000},
               headers={"Idempotency-Key": str(uuid.uuid4())})
    assert (r.status_code, r.json()["error"]) == (409, "price_changed")
    o = ok(put(a, o, line(a)))
    assert owed(a, o) == cents and pay(a, o["id"], "card", cents, cents).status_code == 201 and broken(a) == []


def test_a_refusal_leaves_nothing_and_a_repeat_gets_its_payment(a, clock, lunch):
    """The till may forget the key of a refused payment only because the server proves there is none (test_money_answers.py)."""
    a.open_drawer()
    known = lambda key: a.get(f"/api/v1/operations/{key}").json()["status"]          # noqa: E731
    for no, how in enumerate(("cash", "card", "whole", "sale")):
        at(clock, "10.03 13:59")
        e = a.post(f"/api/v1/registers/{a.register_id()}/express-order", {}).json()
        o = ok(put(a, e, line(a)))

        def go(key, how=how, o=o):
            if how == "sale":
                return cash(a, expected_total_cents=190, key=key)
            if how == "whole":
                return a.post(f"/api/v1/orders/{o['id']}/pay-cash", {"version": o["version"], "register_id": a.register_id(), "tendered_cents": 1000},
                              headers={"Idempotency-Key": key})
            return pay(a, o["id"], how, 190, 190, key=key, **({"tendered_cents": 190} if how == "cash" else {}))
        late, done = str(uuid.uuid4()), str(uuid.uuid4())
        at(clock, "10.03 14:00")
        r = go(late)
        assert (r.status_code, r.json()["error"], known(late)) == (409, "price_changed", "not_recorded"), how
        at(clock, "10.03 13:59")
        assert go(done).status_code == 201, how
        at(clock, "10.03 14:00")
        assert go(done).status_code in (200, 201) and known(done) == "recorded", how
        assert len(a.get("/api/v1/sales").json()) == no + 1, how
    assert broken(a) == []


def test_a_part_paid_counter_bill_keeps_its_prices(a, clock, lunch):
    a.open_drawer()
    at(clock, "10.03 13:59")
    e = a.post(f"/api/v1/registers/{a.register_id()}/express-order", {}).json()
    o = ok(put(a, e, line(a, qty=2)))
    assert pay(a, o["id"], "card", 100, 380).status_code == 201
    at(clock, "10.03 14:05")
    assert pay(a, o["id"], "card", 280, 380).status_code == 201 and broken(a) == []


# ------------------------------------------------------------------ no other discount


def test_a_time_price_takes_no_other_discount(a, m, clock, lunch):  # noqa: F811
    at(clock, "10.03 12:00")
    o = ok(put(a, open_order(a, "A1"), line(a, qty=2), line(a, "SAI")))
    kohv, sai = (next(x for x in o["lines"] if x["product_id"] == a.product_id(k)) for k in ("KOHV", "SAI"))
    r = m.put(f"/api/v1/orders/{o['id']}/lines/{kohv['product_id']}/discount", {
        "version": o["version"], "line_id": kohv["line_id"], "pct": 10, "reason_code": "REGULAR"})
    assert (r.status_code, r.json()["error"]) == (422, "discount_refused") and "time price" in r.text
    o = ok(m.put(f"/api/v1/orders/{o['id']}/discount", {"version": o["version"], "pct": 10, "reason_code": "REGULAR"}))
    assert {x["product_id"]: x["discount_pct"] for x in o["lines"]} == {kohv["product_id"]: None, sai["product_id"]: 10}
    assert owed(a, o) == 380 + 199 - 20
    q = a.post("/api/v1/sales/quote", {"register_id": a.register_id(), "lines": [line(a), line(a, "SAI")], "discount": {"pct": 10, "reason_code": "REGULAR"}}).json()
    assert [x["discount_pct"] for x in q["lines"]] == [None, 10]
    r = a.post("/api/v1/sales/quote", {"register_id": a.register_id(), "lines": [line(a, own={"pct": 10, "reason_code": "REGULAR"})]})
    assert r.status_code == 422 and "time price" in r.text


def test_what_was_ordered_before_lunch_still_takes_one(a, m, clock, lunch):  # noqa: F811
    at(clock, "10.03 10:50")
    o = ok(put(a, open_order(a, "A1"), line(a, qty=2)))
    at(clock, "10.03 11:30")
    o = ok(m.put(f"/api/v1/orders/{o['id']}/discount", {"version": o["version"], "pct": 10, "reason_code": "REGULAR"}))
    assert owed(a, o) == 450
    o = ok(put(a, o, line(a, qty=3, line_id=o["lines"][0]["line_id"])))
    assert owed(a, o) == 450 + 190 and [x["discount_pct"] for x in sorted(o["lines"], key=lambda x: x["quantity"])] == [None, 10]


def test_a_combo_is_never_dearer_than_its_parts_now(a, clock, lunch):
    at(clock, "10.03 09:30")
    combo = make(a, cents=400)                                                       # 2,50 + 1,99 = 4,49
    at(clock, "10.03 10:30")
    seen = lambda: a.get(f"/api/v1/combos?register_id={a.register_id()}").json()[0]["offered"]       # noqa: E731
    parts = [line(a, k, combo={"id": combo, "no": 1}) for k in ("KOHV", "SAI")]
    assert seen() is True
    o = ok(put(a, open_order(a, "A1"), *parts))
    at(clock, "10.03 11:30")                                                         # 1,90 + 1,99 = 3,89
    assert seen() is False
    r = a.post("/api/v1/sales/quote", {"register_id": a.register_id(), "lines": parts})
    assert r.status_code == 422 and r.json()["error"] == "combo_refused"
    o = ok(put(a, o, *[{**x, "quantity": 2} for x in back(o)]))                       # the combo on the bill stays what it was
    assert owed(a, o) == 800 and len(o["lines"]) == 2
    make(a, name="Lõuna", cents=380)                                                  # checked against the usual prices, whatever the hour


# ------------------------------------------------------------------ OFFICE


def test_four_eyes_and_one_decision(a, clock):
    at(clock, "10.03 12:00")
    r = ask(a)
    tid = r.json()["id"]
    assert price(a)["price_cents"] == 250
    assert step(a, tid, who="esimene").status_code == 403 and price(a)["price_cents"] == 250
    clock.at += timedelta(minutes=1)
    assert step(a, tid).status_code == 200 and price(a)["price_cents"] == 190
    assert step(a, tid).status_code == 409 and step(a, tid, "reject").status_code == 409


@pytest.mark.parametrize("who, status", [("teine", "rejected"), ("esimene", "withdrawn")])
def test_a_proposal_turned_down_changes_no_price_and_frees_the_hours(a, clock, who, status):
    at(clock, "10.03 12:00")
    tid = ok(ask(a), 201)["id"]
    r = step(a, tid, "reject", who=who)
    assert r.status_code == 200 and r.json()["status"] == status, r.text
    assert price(a)["price_cents"] == 250
    assert step(a, tid, "reject", who=who).status_code == 409 and step(a, tid, who="kolmas").status_code == 409
    assert price(a)["price_cents"] == 250
    on_sale(a, cents=200)                                                        # the same hours may be asked for again
    assert price(a)["price_cents"] == 200


def test_overlap_is_refused_by_name_and_neighbours_are_not(a, clock, lunch):
    r = ask(a, cents=200, frm=13 * H, to=15 * H, days=1)
    assert r.status_code == 409 and "overlaps 31 11.00-14.00 190 approved" in r.text
    assert ask(a, cents=200, frm=14 * H, to=15 * H).status_code == 201
    r = ask(a, cents=210, frm=14 * H + 30, to=16 * H, who="kolmas")
    assert r.status_code == 409 and "200 draft" in r.text
    assert ask(a, cents=200, days=32).status_code == 201 and ask(a, "SAI", cents=150).status_code == 201


def test_two_people_at_once_and_one_wins(a, clock):
    at(clock, "10.03 09:00")
    with ThreadPoolExecutor(4) as pool:
        got = list(pool.map(lambda i: ask(a, cents=180 + i, who=f"inimene{i}").status_code, range(4)))
    assert sorted(got) == [201, 409, 409, 409]


def test_a_change_takes_the_place_of_the_old_one_when_it_is_approved(a, clock, lunch):
    a.open_drawer()
    at(clock, "10.03 12:00")
    assert cash(a).json()["total_cents"] == 190
    r = ask(a, cents=210, replaces_id=lunch)
    assert r.status_code == 201 and price(a)["price_cents"] == 190                   # until then the old one holds
    assert ask(a, cents=220, replaces_id=lunch, who="kolmas").status_code == 409
    r = ask(a, cents=215, replaces_id=r.json()["id"])                                   # the own waiting one is written again
    clock.at += timedelta(minutes=5)
    assert step(a, r.json()["id"]).status_code == 200 and price(a)["price_cents"] == 215
    assert cash(a).json()["total_cents"] == 215 and broken(a) == []
    [now] = a.as_role("manager").get(f"/api/v1/pricing/products/{a.product_id('KOHV')}/time-prices").json()["rows"]
    assert (now["price_cents"], now["usual_cents"], now["holds_now"]) == (215, 250, True)


def test_ending_it_brings_the_usual_price_back_and_history_stays(a, clock, lunch):
    a.open_drawer()
    at(clock, "10.03 12:00")
    o = ok(put(a, open_order(a, "A1"), line(a)))
    assert cash(a).json()["total_cents"] == 190
    clock.at += timedelta(minutes=5)
    assert step(a, lunch, "end").status_code == 200 == step(a, lunch, "end").status_code
    assert price(a)["price_cents"] == 250 and owed(a, o) == 190
    clock.at += timedelta(minutes=5)
    assert cash(a).json()["total_cents"] == 250 and pay(a, o["id"], "card", 190, 190).status_code == 201 and broken(a) == []


def test_the_check_finds_a_price_that_did_not_hold_then(a, clock, lunch):
    a.open_drawer()
    at(clock, "10.03 15:00")
    assert cash(a).json()["total_cents"] == 250
    with a.app.state.session_factory.begin() as s:
        s.execute(update(SaleLine).values(unit_price_cents=190))                       # past the guard: as if by hand in the database
    assert "R14.sale_prices" in broken(a)


def test_a_price_nobody_else_approved_is_found(a, clock, lunch):
    with a.app.state.session_factory.begin() as s:
        s.get(TimePrice, lunch).decided_by = "esimene"
    with a.app.state.session_factory() as s:
        [bad] = [x for x in reconcile.check(s, "t-a")["checks"] if x["status"] == "fail"]
    assert bad["check"] == "R14.sale_prices"


@pytest.mark.parametrize("bad", [{"frm": 600, "to": 600}, {"frm": 0, "to": 0}, {"cents": 0}, {"days": 0}, {"days": 128}, {"to": 1441}, {"location_id": 999},
                                 {"first_day": "2026-03-12", "last_day": "2026-03-11"}, {"last_day": "2026-03-01"},
                                 {"days": 1, "first_day": "2026-03-10", "last_day": "2026-03-15"}])
def test_what_can_not_be_a_time_price(a, clock, bad):
    assert ask(a, **bad).status_code in (404, 422)


def test_another_company_and_a_cashier_get_nothing(a, b, clock, lunch):
    assert step(b, lunch, "end").status_code == 404
    assert a.as_role("cashier").get("/api/v1/pricing/time-prices").status_code in (200, 403)
    with a.app.state.session_factory.begin() as s:
        s.add(Location(tenant_id="t-a", code="SADAM", name="Sadam"))
    assert b.as_role("manager").get("/api/v1/pricing/time-prices").json() == []


def test_a_place_s_own_price_goes_first_and_only_there(a, clock, lunch):
    with a.app.state.session_factory.begin() as s:
        here = s.scalar(select(Location.id).where(Location.tenant_id == "t-a").order_by(Location.id))
        port = Location(tenant_id="t-a", code="SADAM", name="Sadam")
        s.add(port)
        s.flush()
        port = port.id
    own = on_sale(a, cents=170, location_id=port, frm=12 * H, to=13 * H)                  # inside the one of every place
    from axar_pos import catalog
    def cents(place, when):
        at(clock, when)
        with a.app.state.session_factory() as s:
            return catalog.resolve(s, "t-a", s.get(Product, a.product_id("KOHV")), place, clock.at)
    assert [cents(port, f"11.03 {t}")[0] for t in ("10:59", "11:00", "12:00", "13:00", "14:00")] == [250, 190, 170, 190, 250]
    assert [cents(here, f"11.03 {t}")[0] for t in ("11:00", "12:00", "14:00")] == [190, 190, 250]
    assert cents(port, "11.03 12:30")[1:] == ("time", own)


def test_goods_not_sold_at_a_place_stay_unsold(a, clock, lunch):
    from axar_pos import catalog
    with a.app.state.session_factory.begin() as s:
        p = s.get(Product, a.product_id("KOHV"))
        place = s.scalar(select(Location).where(Location.tenant_id == "t-a").order_by(Location.id))
        pl = catalog.own_list(s, "t-a", place.id, actor="x", now=clock.at)
        v = catalog.propose_price(s, "t-a", actor="x", now=clock.at, product_id=p.id, price_list_id=pl.id, price_cents=None)
        catalog.approve_price(s, "t-a", v.id, approver="y", now=clock.at)
        place = place.id
    at(clock, "10.03 12:00")
    assert not [x for x in a.get(f"/api/v1/products?register_id={a.register_id()}").json() if x["sku"] == "KOHV"]
    assert ask(a, cents=150, location_id=place, frm=15 * H, to=16 * H).status_code == 422


def test_an_extra_has_its_time_price_too(a, clock, lunch):
    """Kohv as an extra of Saiake: 1,90 at lunch, 2,50 after it."""
    a.open_drawer()
    a.as_role("manager").post(f"/api/v1/catalog/products/{a.product_id('SAI')}/extras", {"extra_id": a.product_id("KOHV")})
    at(clock, "10.03 13:50")
    kohv = a.product_id("KOHV")
    o = ok(put(a, open_order(a, "A1"), line(a, "SAI", extras=[kohv])))
    at(clock, "10.03 14:10")
    o = ok(put(a, o, line(a, "SAI", 2, extras=[kohv], line_id=o["lines"][0]["line_id"])))
    assert [x["extras"][0]["held_price_cents"] for x in o["lines"]] == [190, 250] and owed(a, o) == 2 * 199 + 190 + 250
    assert pay(a, o["id"], "card", 838, 838).status_code == 201 and broken(a) == []
    with a.app.state.session_factory() as s:
        assert len(s.scalars(select(OrderLine)).all()) == 2


def test_every_refusal_is_said_in_estonian_in_the_office():
    """The form knows a refusal by its words: a new one, or a changed one, fails here and not before the person."""
    from test_office_forms import ROOT, _refusals
    said = re.findall(r"^  \[/(.+?)/, \(", (ROOT / "static/office/office-time-prices.mjs").read_text(encoding="utf-8"), re.M)
    server = _refusals("time_prices.py")
    assert len(server) > 10
    assert [x for x in server if not any(re.search(r, x[1]) for r in said) and not x[1].startswith("overlaps")] == []


def test_the_front_page_says_that_one_waits(a, clock, lunch):
    ask(a, "SAI", cents=150)
    seen = [a.as_role("manager", cashier=who).get("/api/v1/admin/today").json()["waiting"] for who in ("esimene", "teine")]
    assert [(x["prices"], x["own_prices"]) for x in seen] == [(0, 1), (1, 0)]
