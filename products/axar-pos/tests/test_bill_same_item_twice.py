"""ROADMAP_ONE 1.4, part 1 (server): one burger without onion and one plain are two lines of a bill.

Each line has its own id, note, course and discount; every action on the bill names the line it means.
A till that does not know line ids works as before and is never guessed for. Every expected sum is
written out here. SQLite and PostgreSQL (RLS)."""

import os
import sqlite3
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, delete, inspect, select, text, update
from sqlalchemy.exc import IntegrityError
from test_open_bill_price import failed, reprice
from test_order_void import void
from test_order_void_approval import approve_void, table_with_sent_item
from test_auth import settings as real_settings, shop, world  # noqa: F401 - fixtures
from test_orders import open_order, send, set_lines, table_id
from test_payments import bill, pay
from test_sqlite_upgrade import OLDEST
from test_table_transfer import merge, r11

from axar_pos import db
from axar_pos.models import Kitchen, KitchenRoute, Location, OrderLine, Product, Sale

PLAIN, NO_ONION = None, "ilma sibulata"


@pytest.fixture
def settings(request, clock, database_urls):
    """The demo settings of the suite, or the real identity where a test asks for ``shop``."""
    from axar_pos.config import Settings
    if "shop" in request.fixturenames:
        return real_settings.__wrapped__(clock, database_urls)
    return Settings(database_url=database_urls[0], admin_database_url=database_urls[1], demo_identity=True, clock=clock)


def put(api, order, rows):
    """rows: (sku, quantity, note[, line_id[, more]])"""
    lines = []
    for sku, qty, note, *rest in rows:
        row = {"product_id": api.product_id(sku), "quantity": qty, "note": note}
        if rest and rest[0] is not None:
            row["line_id"] = rest[0]
        lines.append({**row, **(rest[1] if len(rest) > 1 else {})})
    return api.put(f"/api/v1/orders/{order['id']}/lines", {"version": order["version"], "lines": lines})


def ok(r, code=200):
    assert r.status_code == code, r.text
    return r.json()


def on(order):
    return [(ln["quantity"], ln["sent_quantity"], ln["note"]) for ln in order["lines"]]


def ids(order):
    return {ln["note"]: ln["line_id"] for ln in order["lines"]}


def order(api, oid):
    return ok(api.get(f"/api/v1/orders/{oid}"))


def two(api, code="A1", plain=2, special=1):
    return ok(put(api, open_order(api, code), [("SAI", plain, PLAIN), ("SAI", special, NO_ONION)]))


def two_sent(api, code="A1", **kw):
    return ok(send(api, two(api, code, **kw)), 201)["order"]


def split(api, o, code, rows):
    return api.post(f"/api/v1/orders/{o['id']}/split", {"version": o["version"], "table_id": table_id(api, code), "lines": rows})


def void_line(api, o, line_id, qty=1, approval=None, key=None):
    pid = next(ln["product_id"] for ln in o["lines"] if ln["line_id"] == line_id)
    return api.post(f"/api/v1/orders/{o['id']}/void", {
        "version": o["version"], "product_id": pid, "line_id": line_id, "quantity": qty, "reason_code": "CUSTOMER_CHANGED"},
        {"Idempotency-Key": key or str(uuid.uuid4()), **({"X-Approval-Id": approval} if approval else {})})


def discount(api, o, line_id, pct, approval=None, reason="STAFF"):
    pid = next(ln["product_id"] for ln in o["lines"] if ln["line_id"] == line_id)
    return api.c.put(f"/api/v1/orders/{o['id']}/lines/{pid}/discount", json={
        "version": o["version"], "line_id": line_id, "pct": pct, "reason_code": reason},
        headers={**api.h, **({"X-Approval-Id": approval} if approval else {})})


# ------------------------------------------------------------------ writing the lines


def test_the_whole_way_from_two_lines_to_the_receipt(a, app):
    a.open_drawer()
    o = two(a)
    assert on(o) == [(2, 0, PLAIN), (1, 0, NO_ONION)] and len(set(ids(o).values())) == 2
    r = ok(send(a, o), 201)
    assert [(ln["quantity"], ln["note"]) for ln in r["ticket"]["lines"]] == [(2, PLAIN), (1, NO_ONION)]
    assert bill(a, o["id"])["total_cents"] == 597                                 # 3 x 1,99
    assert ok(pay(a, o["id"], "card", 597, 597), 201)["bill"]["status"] == "paid"
    [sale] = ok(a.get("/api/v1/sales"))
    sale = ok(a.get(f"/api/v1/sales/{sale['id']}"))
    assert [(ln["line_no"], ln["quantity"], ln["gross_cents"]) for ln in sale["lines"]] == [(1, 2, 398), (2, 1, 199)]
    ok(a.as_role("manager").refund(sale["id"], [(2, 1)]), 201)                    # the one without onion
    assert a.as_role("manager").refund(sale["id"], [(2, 1)]).status_code in (409, 422)
    assert failed(app) == []


def test_a_line_keeps_its_id_while_the_others_change(a):
    o = two(a)
    was = ids(o)
    o = ok(put(a, o, [("SAI", 5, NO_ONION, was[NO_ONION]), ("KOHV", 1, PLAIN), ("SAI", 1, "topelt juust")]))
    assert on(o) == [(5, 0, NO_ONION), (1, 0, PLAIN), (1, 0, "topelt juust")]
    assert ids(o)[NO_ONION] == was[NO_ONION] and was[PLAIN] not in ids(o).values()


def test_a_removed_lines_id_never_names_another_line(a):
    """A manager's approval names the line id; SQLite would hand the highest one out again."""
    o = two(a)
    gone = ids(o)[NO_ONION]
    o = ok(put(a, o, [("SAI", 2, PLAIN, ids(o)[PLAIN])]))
    o = ok(put(a, o, [("SAI", 2, PLAIN, ids(o)[PLAIN]), ("SAI", 1, "kahjustatud")]))
    assert gone not in ids(o).values()


def test_a_till_that_does_not_know_line_ids_works_as_before(a):
    o = ok(put(a, open_order(a), [("SAI", 1, PLAIN), ("KOHV", 1, PLAIN)]))
    was = {ln["product_id"]: ln["line_id"] for ln in o["lines"]}
    o = ok(put(a, o, [("SAI", 3, NO_ONION), ("KOHV", 1, PLAIN)]))
    assert {ln["product_id"]: ln["line_id"] for ln in o["lines"]} == was
    assert on(o) == [(3, 0, NO_ONION), (1, 0, PLAIN)]


@pytest.mark.parametrize("rows", [
    lambda i: [("SAI", 1, PLAIN)],                                                # which of the two?
    lambda i: [("SAI", 1, PLAIN, i[PLAIN]), ("SAI", 2, "x", i[PLAIN])],           # one line twice
    lambda i: [("SAI", 1, PLAIN, i[PLAIN]), ("SAI", 1, PLAIN)],                   # cannot be told apart
    lambda i: [("SAI", 1, NO_ONION, i[PLAIN]), ("SAI", 1, NO_ONION, i[NO_ONION])],
    lambda i: [("SAI", 1, PLAIN, 999_999)],                                       # not on this bill
    lambda i: [("KOHV", 1, PLAIN, i[PLAIN])],                                     # another product's line
], ids=["ambiguous", "one-line-twice", "same-as-new", "same-after-edit", "unknown", "other-product"])
def test_an_unclear_request_is_refused_and_changes_nothing(a, rows):
    o = two(a)
    r = put(a, o, rows(ids(o)))
    assert r.status_code == 422 and r.json()["error"] == "invalid_order", r.text
    assert order(a, o["id"]) == o


def test_a_line_of_another_bill_or_company_is_not_on_this_one(a, b):
    o, other = two(a), two(a, "A2")
    assert put(a, o, [("SAI", 1, PLAIN, ids(other)[PLAIN])]).status_code == 422
    theirs = open_order(b, "B1")
    r = b.put(f"/api/v1/orders/{theirs['id']}/lines", {"version": theirs["version"], "lines": [
        {"product_id": b.product_id("B-SECRET"), "quantity": 1, "line_id": ids(o)[PLAIN]}]})
    assert r.status_code == 422
    assert b.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "lines": []}).status_code == 404
    assert order(a, o["id"]) == o


def test_an_old_copy_of_the_bill_is_told_to_reload(a):
    """The line is gone, or there are two now: the answer is "the bill changed", which a till reloads after."""
    old = two(a)
    now = ok(put(a, old, [("SAI", 2, PLAIN, ids(old)[PLAIN]), ("SAI", 1, "uus")]))
    gone = ids(old)[NO_ONION]
    pid = a.product_id("SAI")
    for r in (put(a, old, [("SAI", 1, NO_ONION, gone)]), put(a, old, [("SAI", 1, PLAIN)]), void_line(a, old, gone),
              void(a, old, pid), discount(a, old, gone, 10),
              split(a, old, "A2", [{"product_id": pid, "line_id": gone, "quantity": 1}])):
        assert r.status_code == 409 and r.json()["error"] == "order_changed", r.text
    assert order(a, old["id"]) == now


def test_what_the_kitchen_has_is_locked_line_by_line(a):
    o = two_sent(a)
    i = ids(o)
    assert put(a, o, [("SAI", 2, PLAIN, i[PLAIN])]).status_code == 422            # a sent line only leaves as a void
    r = put(a, o, [("SAI", 2, PLAIN, i[PLAIN]), ("SAI", 1, "muu", i[NO_ONION])])
    assert r.status_code == 409 and r.json()["error"] == "note_locked"
    r = put(a, o, [("SAI", 2, PLAIN, i[PLAIN], {"course": 2}), ("SAI", 1, NO_ONION, i[NO_ONION])])
    assert r.status_code == 409 and r.json()["error"] == "course_locked"
    o = ok(put(a, o, [("SAI", 2, PLAIN, i[PLAIN]), ("SAI", 1, NO_ONION, i[NO_ONION]), ("SAI", 1, "muu")]))
    assert on(o) == [(2, 2, PLAIN), (1, 1, NO_ONION), (1, 0, "muu")]
    assert [ln["note"] for ln in ok(send(a, o), 201)["ticket"]["lines"]] == ["muu"]


def test_two_courses_of_one_item(a, app):
    o = ok(put(a, open_order(a), [("SAI", 1, PLAIN), ("SAI", 1, PLAIN, None, {"course": 2})]))
    r = ok(send(a, o), 201)
    assert [ln["course"] for ln in r["ticket"]["lines"]] == [None]
    r = ok(a.post(f"/api/v1/orders/{o['id']}/kitchen", {"version": r["order"]["version"], "course": 2},
                  {"Idempotency-Key": "course-two-0001"}), 201)
    assert [ln["course"] for ln in r["ticket"]["lines"]] == [2]
    assert r11(app)["status"] == "ok"


def test_a_new_line_of_an_item_on_the_bill_costs_what_the_item_costs_there(a, app, clock):
    a.open_drawer()
    o = ok(put(a, open_order(a), [("KOHV", 2, PLAIN)]))
    reprice(app, clock, 300)
    o = ok(put(a, o, [("KOHV", 1, PLAIN, ids(o)[PLAIN]), ("KOHV", 1, "suur tass")]))
    assert bill(a, o["id"])["total_cents"] == 500                                 # not 5,50
    ok(pay(a, o["id"], "card", 500, 500), 201)
    assert failed(app) == []                                                      # R14 proves both lines


def test_dividing_an_item_that_is_sold_out_is_not_ordering_more(a):
    o = ok(put(a, open_order(a), [("SAI", 3, PLAIN)]))
    ok(a.put(f"/api/v1/registers/{a.register_id()}/sold-out", {"product_id": a.product_id("SAI"), "sold_out": True}))
    line = ids(o)[PLAIN]
    r = put(a, o, [("SAI", 3, PLAIN, line), ("SAI", 1, NO_ONION)])
    assert r.status_code == 409, r.text
    o = ok(put(a, o, [("SAI", 2, PLAIN, line), ("SAI", 1, NO_ONION)]))
    assert on(o) == [(2, 0, PLAIN), (1, 0, NO_ONION)]


def test_two_tills_add_a_line_at_once_and_one_wins(a):
    o = ok(put(a, open_order(a), [("SAI", 1, PLAIN)]))
    line = ids(o)[PLAIN]
    with ThreadPoolExecutor(6) as pool:
        got = list(pool.map(lambda n: put(a, o, [("SAI", 1, PLAIN, line), ("SAI", 1, f"laud {n}")]), range(6)))
    assert sorted(r.status_code for r in got) == [200] + [409] * 5
    assert len(order(a, o["id"])["lines"]) == 2


# ------------------------------------------------------------------ void and discount


def now_made_in(app, clock, name):
    """The office sends the item's station to this kitchen from now on."""
    with app.state.session_factory.begin() as s:
        p = s.scalar(select(Product).where(Product.tenant_id == "t-a", Product.sku == "SAI"))
        place = s.scalar(select(Location.id).where(Location.tenant_id == "t-a"))
        k = Kitchen(tenant_id="t-a", location_id=place, name=name, active=True, created_at=clock.at)
        s.add(k)
        s.execute(delete(KitchenRoute).where(KitchenRoute.tenant_id == "t-a"))
        s.flush()
        s.add(KitchenRoute(tenant_id="t-a", location_id=place, station=p.prep_station, kitchen_id=k.id))


def test_a_void_takes_the_line_it_names_and_tells_the_kitchen_which(a, app, clock):
    o = ok(put(a, open_order(a), [("SAI", 2, PLAIN)]))
    now_made_in(app, clock, "Köök 1")
    o = ok(send(a, o), 201)["order"]
    now_made_in(app, clock, "Köök 2")
    o = ok(put(a, o, [("SAI", 2, PLAIN, ids(o)[PLAIN]), ("SAI", 1, NO_ONION)]))
    o = ok(send(a, o), 201)["order"]
    assert void(a, o, a.product_id("SAI")).status_code == 422                     # which of the two?
    assert void_line(a, o, ids(o)[NO_ONION], qty=2).status_code == 422            # only one was sent
    r = ok(void_line(a, o, ids(o)[NO_ONION], key="void-one-0001"), 201)
    assert on(r["order"]) == [(2, 2, PLAIN)]
    [ln] = r["ticket"]["lines"]
    assert (ln["quantity"], ln["note"], ln["kitchen"]) == (1, "TÜHISTA (ilma sibulata) – klient loobus", "Köök 2")
    again = void_line(a, o, ids(o)[NO_ONION], key="void-one-0001")                # the answer was lost
    assert again.status_code == 200 and on(again.json()["order"]) == [(2, 2, PLAIN)]
    r = ok(void_line(a, r["order"], ids(o)[PLAIN]), 201)
    assert (r["ticket"]["lines"][0]["note"], r["ticket"]["lines"][0]["kitchen"]) == ("TÜHISTA – klient loobus", "Köök 1")
    assert r11(app)["status"] == "ok", r11(app)


def test_a_discount_is_on_the_line_it_names(a, app):
    a.open_drawer()
    o = two(a)
    r = a.put(f"/api/v1/orders/{o['id']}/lines/{a.product_id('SAI')}/discount",
              {"version": o["version"], "pct": 10, "reason_code": "STAFF"})
    assert r.status_code == 422                                                   # which of the two?
    o = ok(discount(a, o, ids(o)[NO_ONION], 100))
    assert [(ln["note"], ln["discount_pct"]) for ln in o["lines"]] == [(PLAIN, None), (NO_ONION, 100)]
    assert bill(a, o["id"])["total_cents"] == 398                                 # the third is on the house
    ok(pay(a, o["id"], "card", 398, 398), 201)
    assert failed(app) == []


def test_an_approval_is_for_one_line_only(shop, world):  # noqa: F811
    o, pid = table_with_sent_item(shop)
    till = shop["till"]
    plain = o["lines"][0]["line_id"]
    o = ok(till.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "lines": [
        {"product_id": pid, "quantity": 2, "line_id": plain}, {"product_id": pid, "quantity": 1, "note": NO_ONION}]}))
    o = ok(till.post(f"/api/v1/orders/{o['id']}/kitchen", {"version": o["version"]}, {"Idempotency-Key": "second-line-01"}), 201)["order"]
    other = ids(o)[NO_ONION]

    def approve(action, line, **more):
        return ok(till.post("/api/v1/auth/approvals", {"action": action, "approver_id": shop["manager"], "pin": "7351", "request": {
            "order_id": o["id"], "product_id": pid, "line_id": line, **more}}), 201)["approval_id"]
    off = approve("discount", plain, pct=50, reason_code="STAFF")
    assert discount(till, o, other, 50, off).json()["error"] == "approval_invalid"
    yes = approve("order_void", plain, quantity=1, reason_code="CUSTOMER_CHANGED")
    assert void_line(till, o, other, approval=yes).json()["error"] == "approval_invalid"
    whole = approve_void(shop, o, pid).json()["approval_id"]                       # names no line
    assert void_line(till, o, other, approval=whole).json()["error"] == "approval_invalid"
    assert void_line(till, o, plain, approval=yes).status_code == 201
    o = order(till, o["id"])
    o = ok(discount(till, o, plain, 50, off))
    assert [(ln["quantity"], ln["discount_pct"]) for ln in o["lines"]] == [(1, 50), (1, None)]


# ------------------------------------------------------------------ split and merge


@pytest.mark.parametrize("note", [PLAIN, NO_ONION])
def test_a_split_moves_the_line_it_names_also_in_the_kitchen(a, app, note):
    o = two_sent(a, plain=2, special=2)
    pid = a.product_id("SAI")
    assert split(a, o, "A2", [{"product_id": pid, "quantity": 1}]).status_code == 422
    src = ok(split(a, o, "A2", [{"product_id": pid, "line_id": ids(o)[note], "quantity": 1}]))
    stays = {PLAIN: 2, NO_ONION: 2, note: 1}
    assert on(src) == [(stays[n], stays[n], n) for n in (PLAIN, NO_ONION)]
    there = order(a, open_order(a, "A2")["id"])
    assert on(there) == [(1, 1, note)]
    [t] = ok(a.get("/api/v1/kitchen/tickets"))
    assert sorted((ln["note"] or "", ln["to_table"] or t["table_name"], ln["quantity"]) for ln in t["lines"]) == sorted(
        [(n or "", "Laud A1", stays[n]) for n in (PLAIN, NO_ONION)] + [(note or "", "Laud A2", 1)])
    assert bill(a, src["id"])["total_cents"] + bill(a, there["id"])["total_cents"] == 4 * 199
    assert r11(app)["status"] == "ok", r11(app)


def test_both_lines_go_together_and_come_back(a, app):
    o = ok(put(a, open_order(a), [("SAI", 2, PLAIN), ("SAI", 1, NO_ONION), ("KOHV", 1, PLAIN)]))
    o = ok(send(a, o), 201)["order"]
    pid = a.product_id("SAI")
    rows = [{"product_id": pid, "line_id": ln["line_id"], "quantity": ln["quantity"]} for ln in o["lines"][:2]]
    src = ok(split(a, o, "A2", rows))
    assert on(src) == [(1, 1, PLAIN)]
    there = order(a, open_order(a, "A2")["id"])
    assert on(there) == [(2, 2, PLAIN), (1, 1, NO_ONION)]
    back = ok(merge(a, there, src))
    assert on(back) in ([(2, 2, PLAIN), (1, 1, NO_ONION), (1, 1, PLAIN)], [(1, 1, PLAIN), (2, 2, PLAIN), (1, 1, NO_ONION)])
    assert bill(a, back["id"])["total_cents"] == 597 + 250
    assert r11(app)["status"] == "ok", r11(app)


def test_a_merge_joins_each_line_to_its_own(a, app):
    src, dst = two_sent(a, "A2", plain=1, special=3), two(a, "A1")
    got = ok(merge(a, src, dst))
    assert on(got) == [(3, 1, PLAIN), (4, 3, NO_ONION)] and ids(got) == ids(dst)
    assert bill(a, got["id"])["total_cents"] == 7 * 199
    assert r11(app)["status"] == "ok", r11(app)


def test_a_merge_puts_another_note_beside_the_plain_one_through_to_the_receipt(a, app):
    a.open_drawer()
    dst = ok(put(a, open_order(a, "A1"), [("SAI", 1, PLAIN)]))
    src = two_sent(a, "A2", plain=1, special=2)
    got = ok(merge(a, src, dst))
    assert on(got) == [(2, 1, PLAIN), (2, 2, NO_ONION)]
    assert ids(got) == {PLAIN: ids(dst)[PLAIN], NO_ONION: ids(src)[NO_ONION]}
    assert merge(a, src, dst).status_code == 409                                  # the answer was lost: not twice
    assert order(a, src["id"])["lines"] == [] and order(a, dst["id"]) == got
    # The merged bill is an ordinary one: change it, send it, void one, pay it.
    got = ok(put(a, got, [("SAI", 3, PLAIN, ids(got)[PLAIN]), ("SAI", 2, NO_ONION, ids(got)[NO_ONION])]))
    r = ok(send(a, got), 201)
    assert [(ln["quantity"], ln["note"]) for ln in r["ticket"]["lines"]] == [(2, PLAIN)]
    r = ok(void_line(a, r["order"], ids(got)[NO_ONION]), 201)
    assert r["ticket"]["lines"][0]["note"] == "TÜHISTA (ilma sibulata) – klient loobus"
    assert on(r["order"]) == [(3, 3, PLAIN), (1, 1, NO_ONION)]
    assert ok(pay(a, got["id"], "card", 796, 796), 201)["bill"]["status"] == "paid"    # 4 x 1,99
    [sale] = ok(a.get("/api/v1/sales"))
    sale = ok(a.get(f"/api/v1/sales/{sale['id']}"))
    assert sale["total_cents"] == 796 and [(ln["quantity"], ln["gross_cents"]) for ln in sale["lines"]] == [(3, 597), (1, 199)]
    assert failed(app) == []


def test_a_split_puts_another_note_beside_the_plain_one(a, app):
    src, dst = two_sent(a, "A2", plain=1, special=2), ok(put(a, open_order(a, "A1"), [("SAI", 1, PLAIN)]))
    row = {"product_id": a.product_id("SAI"), "line_id": ids(src)[NO_ONION], "quantity": 1}
    src = ok(split(a, src, "A1", [row]))
    assert on(src) == [(1, 1, PLAIN), (1, 1, NO_ONION)]
    assert on(order(a, dst["id"])) == [(1, 0, PLAIN), (1, 1, NO_ONION)]
    src = ok(split(a, src, "A1", [row]))                                          # the second joins the first
    assert on(src) == [(1, 1, PLAIN)] and on(order(a, dst["id"])) == [(1, 0, PLAIN), (2, 2, NO_ONION)]
    [t] = ok(a.get("/api/v1/kitchen/tickets"))
    assert sorted((ln["note"] or "", ln["to_table"] or t["table_name"], ln["quantity"]) for ln in t["lines"]) == [
        ("", "Laud A2", 1), (NO_ONION, "Laud A1", 2)]
    assert (bill(a, src["id"])["total_cents"], bill(a, dst["id"])["total_cents"]) == (199, 597)
    assert r11(app)["status"] == "ok", r11(app)


def test_a_discount_stays_on_the_line_that_came(a, app):
    a.open_drawer()
    dst = ok(put(a, open_order(a, "A1"), [("SAI", 1, PLAIN)]))
    src = two(a, "A2", plain=1, special=1)
    src = ok(discount(a, src, ids(src)[NO_ONION], 100))
    got = ok(merge(a, src, dst))
    assert [(ln["quantity"], ln["note"], ln["discount_pct"]) for ln in got["lines"]] == [(2, PLAIN, None), (1, NO_ONION, 100)]
    assert ok(pay(a, got["id"], "card", 398, 398), 201)["bill"]["status"] == "paid"
    assert failed(app) == []


def test_two_reasons_for_a_discount_are_not_made_one(a):
    """Both are on the house, so the sum would not change, but one of the two reasons would be lost."""
    src, dst = two(a, "A2"), two(a, "A1")
    src = ok(discount(a, src, ids(src)[PLAIN], 100, reason="STAFF"))
    dst = ok(discount(a, dst, ids(dst)[PLAIN], 100, reason="COMPLAINT"))
    row = {"product_id": a.product_id("SAI"), "line_id": ids(src)[PLAIN], "quantity": 2}
    for r in (merge(a, src, dst), split(a, src, "A1", [row])):
        assert r.status_code == 409 and r.json()["error"] == "lines_conflict" and "different discount" in r.text, r.text
    assert order(a, src["id"]) == src and order(a, dst["id"]) == dst


def test_an_item_with_two_prices_is_not_put_on_one_bill_under_another_note(a, app, clock):
    """F62: the next edit may not quietly re-price one of the two lines. Since K7 (30.12) each line keeps its own price,
    under its own note, instead of the bills being refused."""
    old = ok(put(a, open_order(a, "A2"), [("KOHV", 1, "suur tass"), ("SAI", 1, PLAIN)]))
    reprice(app, clock, 300)
    new = ok(put(a, open_order(a, "A1"), [("KOHV", 1, PLAIN)]))
    row = {"product_id": a.product_id("KOHV"), "quantity": 1}
    ok(split(a, old, "A1", [row]))
    old, new = order(a, old["id"]), order(a, new["id"])
    assert (bill(a, old["id"])["total_cents"], bill(a, new["id"])["total_cents"]) == (199, 550)
    new = ok(a.put(f"/api/v1/orders/{new['id']}/lines", {"version": new["version"], "lines": [
        {"product_id": x["product_id"], "quantity": x["quantity"] + 1, "line_id": x["line_id"], "note": x["note"]} for x in new["lines"]]}))
    assert sorted((x["held_price_cents"], x["quantity"]) for x in new["lines"]) == [(250, 2), (300, 2)]
    ok(merge(a, old, new))
    assert bill(a, new["id"])["total_cents"] == 1100 + 199


def test_a_typed_amount_on_both_bills_is_not_joined(a, app):
    with app.state.session_factory.begin() as s:
        s.execute(update(Product).where(Product.tenant_id == "t-a", Product.sku == "SAI").values(kind="open_price"))
    src = ok(put(a, open_order(a, "A2"), [("SAI", 1, "lilled", None, {"unit_price_cents": 500}), ("KOHV", 1, PLAIN)]))
    dst = ok(put(a, open_order(a, "A1"), [("SAI", 1, PLAIN, None, {"unit_price_cents": 700})]))
    for r in (merge(a, src, dst), split(a, src, "A1", [{"product_id": a.product_id("SAI"), "quantity": 1}])):
        assert r.status_code == 409 and r.json()["error"] == "lines_conflict" and "typed amount" in r.text, r.text
    assert order(a, src["id"]) == src and order(a, dst["id"]) == dst


def test_two_merges_of_one_bill_at_once_and_one_wins(a, app):
    dst = ok(put(a, open_order(a, "A1"), [("SAI", 1, PLAIN)]))
    src = two_sent(a, "A2")
    with ThreadPoolExecutor(6) as pool:
        got = list(pool.map(lambda _n: merge(a, src, dst), range(6)))
    assert sorted(r.status_code for r in got) == [200] + [409] * 5, [r.text for r in got]
    assert on(order(a, dst["id"])) == [(3, 2, PLAIN), (1, 1, NO_ONION)]
    assert r11(app)["status"] == "ok", r11(app)


def test_reconciliation_still_finds_a_wrong_kitchen_count(a, app):
    o = two_sent(a)
    with app.state.session_factory.begin() as s:
        s.execute(update(OrderLine).where(OrderLine.id == ids(o)[NO_ONION]).values(sent_quantity=0))
    assert r11(app)["status"] == "fail"
    with app.state.session_factory.begin() as s:                                  # same sum, wrong lines
        s.execute(update(OrderLine).where(OrderLine.id == ids(o)[PLAIN]).values(sent_quantity=3))
    assert r11(app)["status"] == "fail"


# ------------------------------------------------------------------ upgrade


def test_an_older_sqlite_till_keeps_its_open_bills(tmp_path):
    path = tmp_path / "old.db"
    c = sqlite3.connect(path)
    c.executescript(OLDEST.read_text())

    def add(table, **given):
        """One row; a column that may not be empty and was not given gets a plain filler."""
        for _n, name, kind, needed, default, key in c.execute(f"PRAGMA table_info({table})").fetchall():
            if needed and default is None and not key and name not in given:
                given[name] = 1 if "INT" in kind or "BOOL" in kind else "2026-12-01 10:00:00" if "DATE" in kind else f"{table}-{name}"
        c.execute(f"INSERT INTO {table} ({', '.join(given)}) VALUES ({', '.join('?' * len(given))})", list(given.values()))
    c.execute("PRAGMA foreign_keys=ON")
    add("tenants", id="t-a")
    add("locations", id=1, tenant_id="t-a")
    add("dining_tables", id=1, tenant_id="t-a", location_id=1)
    add("orders", id="o-1", tenant_id="t-a", location_id=1, table_id=1, status="open")
    for n, qty in ((1, 2), (2, 1)):
        add("products", id=n, tenant_id="t-a", sku=f"P{n}")
        add("order_lines", id=5 + 2 * n, order_id="o-1", tenant_id="t-a", product_id=n, quantity=qty, sent_quantity=1, note=NO_ONION)
    c.commit()
    c.close()
    engine = db.make_engine(f"sqlite:///{path}")
    for _ in range(2):                                                            # every start runs it again
        db.migrate(engine)
        with engine.connect() as conn:
            assert conn.execute(text("SELECT id, order_id, product_id, quantity, sent_quantity, note FROM order_lines ORDER BY id")).all() == [
                (7, "o-1", 1, 2, 1, NO_ONION), (9, "o-1", 2, 1, 1, NO_ONION)]
    assert inspect(engine).get_unique_constraints("order_lines") == []
    assert "order_lines_before_0054" not in inspect(engine).get_table_names()
    engine.dispose()


@pytest.mark.skipif(not os.environ.get("AXAR_TEST_PG"), reason="Alembic runs on PostgreSQL only (set AXAR_TEST_PG)")
def test_postgres_goes_back_only_while_no_bill_needs_two_lines(a, app, database_urls):
    def migrate(rev, step):
        eng = create_engine(database_urls[1])
        try:
            with eng.begin() as c:
                cfg = Config()
                cfg.set_main_option("script_location", str(db.MIGRATIONS))
                cfg.attributes["connection"] = c
                step(cfg, rev)
                return [u["column_names"] for u in inspect(c).get_unique_constraints("order_lines")]
        finally:
            eng.dispose()

    o = two(a)
    with pytest.raises(IntegrityError):
        migrate("0052", command.downgrade)
    assert on(order(a, o["id"])) == [(2, 0, PLAIN), (1, 0, NO_ONION)]             # refused whole
    o = ok(put(a, o, [("SAI", 3, PLAIN, ids(o)[PLAIN])]))
    assert migrate("0052", command.downgrade) == [["order_id", "product_id"]]
    assert migrate("head", command.upgrade) == []
    assert on(order(a, o["id"])) == [(3, 0, PLAIN)]
    with app.state.session_factory() as s:
        assert s.scalars(select(Sale)).all() == []
