"""Owner 07.12 ("tõsta lauda", "ühenda arved"): guests change tables, two tables pay together.

Move: the whole bill (also a partly paid one) goes to a FREE table of the same place.
Merge: an open bill's lines join another open bill; kitchen tickets and voids stay as
history and R11 counts them under the bill that holds the lines. No money moves.
SQLite and PostgreSQL (RLS).
"""

from sqlalchemy import select, update

from axar_pos import reconcile
from axar_pos.models import Order
from test_order_void import void
from test_orders import open_order, send, set_lines, table_id
from test_payments import bill, pay
from test_discounts import m  # noqa: F401  (fixture)


def move(api, order, code):
    return api.post(f"/api/v1/orders/{order['id']}/move", {"version": order["version"], "table_id": table_id(api, code)})


def merge(api, src, dst):
    return api.post(f"/api/v1/orders/{src['id']}/merge", {"version": src["version"], "target_order_id": dst["id"],
                                                          "target_version": dst["version"]})


def r11(app, tenant="t-a"):
    with app.state.session_factory() as s:
        return next(c for c in reconcile.check(s, tenant)["checks"] if c["check"] == "R11.orders_kitchen")


def test_a_bill_moves_to_a_free_table_with_everything_on_it(a, app):
    o = send(a, set_lines(a, open_order(a, "A1"), [("SAI", 2)]).json()).json()["order"]
    r = move(a, o, "A2")
    assert r.status_code == 200, r.text
    moved = r.json()
    assert (moved["id"], moved["table_name"], moved["lines"][0]["sent_quantity"]) == (o["id"], "Laud A2", 2)
    tables = {t["code"]: t["open_order"] for t in a.get("/api/v1/tables").json()}
    assert tables["A1"] is None and tables["A2"]["id"] == o["id"]
    assert a.post(f"/api/v1/tables/{table_id(a, 'A1')}/order").json()["id"] != o["id"]   # A1 is free again
    assert r11(app)["status"] == "ok"


def test_a_partly_paid_bill_moves_too(a):
    o = set_lines(a, open_order(a, "A1"), [("KOHV", 2)]).json()
    assert pay(a, o["id"], "card", 100, 500).status_code == 201
    o = a.get(f"/api/v1/orders/{o['id']}").json()
    r = move(a, o, "A2")
    assert r.status_code == 200 and r.json()["status"] == "partially_paid"
    assert bill(a, o["id"])["paid_cents"] == 100


def test_moving_is_refused_onto_an_occupied_table_or_with_an_old_version(a):
    o1 = set_lines(a, open_order(a, "A1"), [("KOHV", 1)]).json()
    o2 = set_lines(a, open_order(a, "A2"), [("SAI", 1)]).json()
    r = move(a, o1, "A2")
    assert r.status_code == 409 and r.json()["error"] == "table_occupied"
    assert move(a, o1, "A1").status_code == 422                                  # already there
    stale = dict(o2, version=1)
    assert move(a, stale, "A1").status_code in (409,)                            # A1 is taken anyway
    assert a.post(f"/api/v1/orders/{o1['id']}/move", {"version": o1["version"], "table_id": 99999}).status_code == 404


def test_merge_adds_lines_and_keeps_kitchen_history(a, app):
    o1 = send(a, set_lines(a, open_order(a, "A1"), [("SAI", 2), ("KOHV", 1)]).json()).json()["order"]
    o1 = void(a, o1, a.product_id("SAI"), 1).json()["order"]                   # a void on the source bill
    o2 = send(a, set_lines(a, open_order(a, "A2"), [("SAI", 1)]).json()).json()["order"]
    r = merge(a, o1, o2)
    assert r.status_code == 200, r.text
    m = r.json()
    lines = {ln["product_id"]: (ln["quantity"], ln["sent_quantity"]) for ln in m["lines"]}
    assert lines == {a.product_id("SAI"): (2, 2), a.product_id("KOHV"): (1, 1)}
    assert bill(a, o2["id"])["total_cents"] == 2 * 199 + 250
    src = a.get(f"/api/v1/orders/{o1['id']}").json()
    assert src["status"] == "merged" and src["lines"] == []
    tables = {t["code"]: t["open_order"] for t in a.get("/api/v1/tables").json()}
    assert tables["A1"] is None and tables["A2"]["id"] == o2["id"]
    assert r11(app)["status"] == "ok", r11(app)                                 # tickets of A1 count under A2
    m = void(a, m, a.product_id("SAI"), 2).json()["order"]                      # void what A1 had sent, on A2
    assert r11(app)["status"] == "ok", r11(app)
    a.open_drawer()
    assert pay(a, o2["id"], "card", 250, 250).status_code == 201
    assert r11(app)["status"] == "ok", r11(app)


def test_merge_is_refused_when_only_the_discount_differs_or_money_was_taken(a):
    """Another note or course goes beside it (test_bill_same_item_twice.py); a discount alone does not."""
    from test_discounts import discount
    o1 = set_lines(a, open_order(a, "A1"), [("SAI", 1)]).json()
    o2 = discount(a, set_lines(a, open_order(a, "A2"), [("SAI", 1)]).json(), "SAI", 10).json()
    r = merge(a, o1, o2)
    assert r.status_code == 409 and r.json()["error"] == "lines_conflict"
    assert merge(a, o1, o1).status_code == 422                                   # into itself
    o2b = set_lines(a, o2, [("KOHV", 1)]).json()
    assert pay(a, o2b["id"], "card", 100, 250).status_code == 201                # A2 partly paid
    o2b = a.get(f"/api/v1/orders/{o2b['id']}").json()
    r = merge(a, o1, o2b)
    assert r.status_code == 409 and r.json()["error"] == "order_not_open"
    r = merge(a, dict(o1, version=o1["version"] - 1), o2b)
    assert r.status_code == 409


def test_a_stale_target_version_changes_nothing(a):
    o1 = set_lines(a, open_order(a, "A1"), [("SAI", 1)]).json()
    o2 = set_lines(a, open_order(a, "A2"), [("KOHV", 1)]).json()
    r = merge(a, o1, dict(o2, version=o2["version"] - 1))
    assert r.status_code == 409 and r.json()["error"] == "order_changed"
    assert a.get(f"/api/v1/orders/{o1['id']}").json()["status"] == "open"
    assert len(a.get(f"/api/v1/orders/{o2['id']}").json()["lines"]) == 1


def test_another_tenant_cannot_move_or_merge(a, b):
    o = set_lines(a, open_order(a, "A1"), [("SAI", 1)]).json()
    assert b.post(f"/api/v1/orders/{o['id']}/move", {"version": o["version"],
                                                    "table_id": table_id(b, "B1")}).status_code == 404
    ob = set_lines(b, open_order(b, "B1"), [("B-SECRET", 1)]).json()
    assert merge(b, ob, o).status_code == 404


def test_reconciliation_catches_a_merged_bill_that_still_has_lines(a, app):
    o1 = set_lines(a, open_order(a, "A1"), [("SAI", 1)]).json()
    o2 = set_lines(a, open_order(a, "A2"), [("KOHV", 1)]).json()
    with app.state.session_factory() as s:          # tampered: marked merged but lines left behind
        s.execute(update(Order).where(Order.id == o1["id"]).values(status="merged", merged_into=o2["id"]))
        s.commit()
        assert s.scalar(select(Order.status).where(Order.id == o1["id"])) == "merged"
    bad = r11(app)
    assert bad["status"] == "fail" and "merged bill keeps no lines" in str(bad)


def test_an_empty_bill_from_a_tap_does_not_block_a_move(a, app):
    empty = open_order(a, "A2")                                   # someone just tapped A2
    o = send(a, set_lines(a, open_order(a, "A1"), [("SAI", 1)]).json()).json()["order"]
    r = move(a, o, "A2")
    assert r.status_code == 200, r.text
    gone = a.get(f"/api/v1/orders/{empty['id']}").json()
    assert (gone["status"], gone["merged_into"]) == ("merged", o["id"])
    tables = {t["code"]: t["open_order"] for t in a.get("/api/v1/tables").json()}
    assert tables["A2"]["id"] == o["id"]
    assert r11(app)["status"] == "ok", r11(app)


def test_a_bill_with_lines_on_the_target_still_blocks_a_move(a):
    set_lines(a, open_order(a, "A2"), [("KOHV", 1)])
    o = set_lines(a, open_order(a, "A1"), [("SAI", 1)]).json()
    r = move(a, o, "A2")
    assert r.status_code == 409 and r.json()["error"] == "table_occupied"


def _state(a, o):
    x = a.get(f"/api/v1/orders/{o['id']}").json()
    return x["status"], x["version"], [(ln["product_id"], ln["quantity"], ln["discount_pct"]) for ln in x["lines"]]


def test_a_merge_that_would_change_the_amount_owed_is_refused_and_changes_nothing(a, app):
    """AION #126: 1,99 at 50 % is 0,99 per line (half-up 1,00 off); as one line of 2 it is 1,99."""
    from test_discounts import discount
    o1 = discount(a, set_lines(a, open_order(a, "A1"), [("SAI", 1)]).json(), "SAI", 50).json()
    o2 = discount(a, set_lines(a, open_order(a, "A2"), [("SAI", 1)]).json(), "SAI", 50).json()
    assert bill(a, o1["id"])["total_cents"] + bill(a, o2["id"])["total_cents"] == 198
    before = (_state(a, o1), _state(a, o2))
    with app.state.session_factory() as s:
        from axar_pos.models import OutboxEvent
        events_before = s.query(OutboxEvent).count()
    r = merge(a, o1, o2)
    assert r.status_code == 409 and r.json()["error"] == "lines_conflict", r.text
    assert "amount owed" in r.text
    assert (_state(a, o1), _state(a, o2)) == before                       # versions, lines: untouched
    with app.state.session_factory() as s:
        assert s.query(OutboxEvent).count() == events_before               # no events either


def test_repeated_merges_keep_the_total_owed_through_sale_refund_and_vat(a, m, app):
    """Sum of both bills before == merged bill == sale, twice in a row; VAT equals a bill
    typed in directly with the same quantities (VAT is computed on the final line)."""
    from test_discounts import discount, r2
    a.open_drawer()
    dst = discount(a, set_lines(a, open_order(a, "A2"), [("SAI", 1), ("KOHV", 2)]).json(), "KOHV", 10).json()
    for items in ([("SAI", 2)], [("SAI", 1), ("KOHV", 1)]):           # second round: KOHV without discount
        src = set_lines(a, open_order(a, "A1"), items).json()
        owed = bill(a, src["id"])["total_cents"] + bill(a, dst["id"])["total_cents"]
        r = merge(a, src, dst)
        if any(sku == "KOHV" for sku, _ in items):                    # 10 % vs none on KOHV: refused
            assert r.status_code == 409 and r.json()["error"] == "lines_conflict"
            assert bill(a, src["id"])["total_cents"] + bill(a, dst["id"])["total_cents"] == owed
            src = set_lines(a, src, [("SAI", 1)]).json()               # the waiter takes KOHV off A1
            owed = bill(a, src["id"])["total_cents"] + bill(a, dst["id"])["total_cents"]
            r = merge(a, src, dst)
        assert r.status_code == 200, r.text
        dst = r.json()
        assert bill(a, dst["id"])["total_cents"] == owed
    assert [(ln["quantity"], ln["discount_pct"]) for ln in dst["lines"]] == [(4, None), (2, 10)]
    total = bill(a, dst["id"])["total_cents"]
    assert total == 4 * 199 + 500 - 50
    q = a.post("/api/v1/sales/quote", {"lines": [
        {"product_id": a.product_id("SAI"), "quantity": 4},
        {"product_id": a.product_id("KOHV"), "quantity": 2, "discount_pct": 10, "discount_reason": "STAFF"}]}).json()
    p = pay(a, dst["id"], "cash", total, total, tendered_cents=2000)
    assert p.status_code == 201, p.text
    sale = a.get(f"/api/v1/sales/{p.json()['bill']['sale_id']}").json()
    assert (sale["total_cents"], sale["vat_cents"]) == (q["total_cents"], q["vat_cents"])
    assert m.refund(sale["id"], [(1, 4)]).status_code == 201              # all SAI back
    assert r2(app)["status"] == "ok" and r11(app)["status"] == "ok"
