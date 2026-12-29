"""#60 S1 (gap G1): stock write-off and stocktake (inventuur). SQLite and PostgreSQL (AXAR_TEST_PG).

Numbers are computed here from the inputs: 10 kg potatoes delivered at € 50.00 net (€ 5.00 / kg,
500 cents per kg) and 24 bottles at € 24.00 (100 cents each). "SUPP" takes 0.2 kg potatoes per
portion (recipe); "COLA" takes one bottle (stocked item); "KOHV" takes nothing from stock.

A write-off leaves at average cost and is an expense (not COGS). A count compares what was counted
with the book quantity at the count moment ``as_of`` and books the difference on the CURRENT
balance, so a sale after ``as_of`` is not lost; a sale before ``as_of`` whose stock effect is not
booked yet blocks posting (409 pending_stock_events) until the worker has caught up.
"""

from __future__ import annotations

import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from axar_pos import inventory, worker
from axar_pos.db import bind_tenant
from axar_pos.models import AuthEvent, Product, Register, StockMovement
from test_inventory import KG, deliver, recipe

POT_NET, BOTTLE_NET = 5_000, 100


@pytest.fixture
def st(a, app, settings, clock):
    m = a.as_role("manager")
    with app.state.session_factory() as s:
        s.add_all([Product(tenant_id="t-a", sku="COLA", name="Cola 0,5 l", price_cents=250),
                   Product(tenant_id="t-a", sku="SUPP", name="Kartulisupp", price_cents=1240)])
        s.commit()
    loc = next(r for r in a.get("/api/v1/registers").json() if r["code"] == "R1")["location"]["id"]
    wh = m.post("/api/v1/inventory/warehouses", {"location_id": loc, "code": "W1", "name": "Ladu", "is_default": True})
    pot = m.post("/api/v1/inventory/items", {"sku": "POTATO", "name": "Kartul", "kind": "ingredient", "uom": "kg"})
    bot = m.post("/api/v1/inventory/items", {"sku": "BOTTLE", "name": "Cola pudel", "kind": "resale", "uom": "pcs"})
    sup = m.post("/api/v1/inventory/suppliers", {"code": "FARM", "name": "Talu OÜ"})
    inv = {"m": m, "wh": wh.json()["id"], "potato": pot.json()["id"], "sup": sup.json()["id"],
           "supp": a.product_id("SUPP"), "settings": settings, "app": app}
    deliver(inv, extra_lines=[{"item_id": bot.json()["id"], "qty_micro": 24 * KG, "net_cents": 24 * BOTTLE_NET,
                               "vat_rate_bp": 2400}])
    recipe(inv, per_portion=200_000)
    assert m.post("/api/v1/inventory/sell-item", {"product_id": a.product_id("COLA"),
                                                  "item_id": bot.json()["id"]}).status_code == 200
    return {**inv, "a": a, "clock": clock, "bottle": bot.json()["id"], "cola": a.product_id("COLA"),
            "kohv": a.product_id("KOHV")}


def run(st):
    worker.run_once(st["app"].state.request_factory, st["settings"], "t")


def stock(st, item):
    return next(((x["qty_micro"], x["value_cents"]) for x in st["m"].get("/api/v1/inventory/stock").json()
                 if x["item_id"] == item and x["warehouse_id"] == st["wh"]), (0, 0))


def cogs(st):
    return st["m"].get("/api/v1/inventory/margin?business_date=2026-03-10").json()["cogs_cents"]


def write_off(st, lines, reason="spoiled", note=None, key=None, who=None):
    return (who or st["m"]).post("/api/v1/inventory/write-offs",
                                 {"warehouse_id": st["wh"], "reason": reason, "note": note, "lines": lines},
                                 {"Idempotency-Key": key or str(uuid.uuid4())})


def new_count(st, as_of=None, who=None):
    body = {"warehouse_id": st["wh"], "note": "kuu lõpp"}
    if as_of is not None:
        body["as_of"] = as_of.isoformat()
    return (who or st["m"]).post("/api/v1/inventory/counts", body)


def enter(st, cid, lines):
    return st["m"].put(f"/api/v1/inventory/counts/{cid}/lines",
                       {"lines": [{"item_id": i, "counted_qty_micro": q, "confirm_zero": z} for i, q, z in lines]})


def post(st, cid, who=None):
    return (who or st["m"]).post(f"/api/v1/inventory/counts/{cid}/post")


def moves(st, kind):
    with st["app"].state.session_factory() as s:
        return s.scalar(select(func.count()).select_from(StockMovement).where(StockMovement.kind == kind))


def audits(st, kind):
    with st["app"].state.session_factory() as s:
        return [json.loads(e.detail) for e in s.scalars(select(AuthEvent).where(AuthEvent.event == kind))]


def recon_ok(st, r10_status="ok"):
    inv = st["m"].get("/api/v1/inventory/reconciliation").json()
    assert inv["ok"], inv
    rep = st["m"].get("/api/v1/admin/reconciliation").json()
    r10 = next(c for c in rep["checks"] if c["check"].startswith("R10"))
    assert r10["status"] == r10_status, r10     # negative stock is allowed but listed as a warning
    return inv


def sell(st, lines):
    st["a"].open_drawer(10_000) if st["a"].drawer() is None else None
    r = st["a"].sell(lines, 20_000)
    assert r.status_code == 201, r.text
    return r.json()


# ------------------------------------------------------------------ write-off


def test_write_off_validates_reason_note_lines_and_key(st):
    pot = st["potato"]
    assert write_off(st, [{"item_id": pot, "qty_micro": KG}], reason="stolen").status_code == 422
    r = write_off(st, [{"item_id": pot, "qty_micro": KG}], reason="other")
    assert r.status_code == 422 and "note" in r.text
    assert write_off(st, [{"item_id": pot, "qty_micro": KG}], reason="other", note="   ").status_code == 422
    assert write_off(st, [{"item_id": pot, "qty_micro": KG, "product_id": st["supp"]}]).status_code == 422
    assert write_off(st, [{"item_id": pot}]).status_code == 422
    assert write_off(st, [{"product_id": st["supp"]}]).status_code == 422
    assert write_off(st, [{"item_id": pot, "qty_micro": 0}]).status_code == 422
    assert write_off(st, []).status_code == 422
    assert write_off(st, [{"item_id": 99_999, "qty_micro": KG}]).status_code == 404
    assert write_off(st, [{"product_id": 99_999, "quantity": 1}]).status_code == 404
    assert write_off(st, [{"product_id": st["kohv"], "quantity": 1}]).status_code == 422   # no stock behind it
    no_key = st["m"].post("/api/v1/inventory/write-offs", {"warehouse_id": st["wh"], "reason": "spoiled",
                                                           "lines": [{"item_id": pot, "qty_micro": KG}]})
    assert no_key.status_code == 422
    assert stock(st, pot) == (10 * KG, POT_NET) and moves(st, "write_off") == 0
    ok = write_off(st, [{"item_id": pot, "qty_micro": KG}], reason="other", note="  rotid  ")
    assert ok.status_code == 201, ok.text
    assert (ok.json()["reason"], ok.json()["note"]) == ("other", "rotid")


def test_write_off_leaves_at_average_cost_as_an_expense_not_cogs(st):
    r = write_off(st, [{"item_id": st["potato"], "qty_micro": 2 * KG}])
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["value_cents"] == 2 * POT_NET // 10 == 1_000
    assert [(x["item_id"], x["qty_micro"], x["value_cents"]) for x in out["lines"]] == [(st["potato"], 2 * KG, 1_000)]
    assert stock(st, st["potato"]) == (8 * KG, 4_000)
    assert cogs(st) == 0                                            # an expense, not cost of goods sold
    assert moves(st, "write_off") == 1
    assert audits(st, "stock.written_off") == [{"write_off": out["id"], "warehouse": st["wh"], "reason": "spoiled",
                                                "lines": 1, "value_cents": 1_000}]
    assert [w["id"] for w in st["m"].get("/api/v1/inventory/write-offs").json()] == [out["id"]]
    recon_ok(st)


def test_write_off_of_a_menu_offer_takes_its_recipe_or_its_item(st):
    r = write_off(st, [{"product_id": st["supp"], "quantity": 3}, {"product_id": st["cola"], "quantity": 2}],
                  reason="damaged")
    assert r.status_code == 201, r.text
    lines = [(x["item_id"], x["qty_micro"], x["value_cents"]) for x in r.json()["lines"]]
    assert lines == [(st["potato"], 600_000, 300), (st["bottle"], 2 * KG, 2 * BOTTLE_NET)]
    assert r.json()["value_cents"] == 500
    assert stock(st, st["potato"]) == (9_400_000, 4_700) and stock(st, st["bottle"]) == (22 * KG, 2_200)
    recon_ok(st)


def test_write_off_replay_books_once_and_another_body_is_refused(st):
    body = [{"item_id": st["potato"], "qty_micro": KG}]
    first = write_off(st, body, key="wo-key-0001")
    again = write_off(st, body, key="wo-key-0001")
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json() == first.json()
    other = write_off(st, [{"item_id": st["potato"], "qty_micro": 2 * KG}], key="wo-key-0001")
    assert other.status_code == 409, other.text
    assert moves(st, "write_off") == 1 and stock(st, st["potato"]) == (9 * KG, 4_500)
    assert len(audits(st, "stock.written_off")) == 1


def test_parallel_write_offs_with_one_key_book_once(st):
    from concurrent.futures import ThreadPoolExecutor

    body = [{"item_id": st["potato"], "qty_micro": KG}]
    with ThreadPoolExecutor(max_workers=4) as pool:
        rs = [f.result() for f in [pool.submit(write_off, st, body, "spoiled", None, "wo-race-01") for _ in range(4)]]
    assert sorted(r.status_code for r in rs) == [200, 200, 200, 201], [r.text for r in rs]
    assert len({r.json()["id"] for r in rs}) == 1
    assert moves(st, "write_off") == 1 and stock(st, st["potato"]) == (9 * KG, 4_500)
    assert len(audits(st, "stock.written_off")) == 1
    recon_ok(st)


def test_write_off_more_than_on_hand_is_booked_and_flagged(st):
    r = write_off(st, [{"item_id": st["potato"], "qty_micro": 12 * KG}])
    assert r.status_code == 201 and r.json()["lines"][0]["negative_stock"] is True
    assert stock(st, st["potato"]) == (-2 * KG, -1_000)          # 10 kg at € 50 + 2 kg at the last cost
    inv = recon_ok(st, "warning")
    assert inv["negative_stock"][0]["item_id"] == st["potato"]


# ------------------------------------------------------------------ stocktake


def test_count_values_gain_and_loss_at_average_cost(st):
    c = new_count(st).json()
    assert c["status"] == "draft" and c["blind"] is True
    assert {x["item_id"] for x in c["lines"]} == {st["potato"], st["bottle"]}
    assert all(x["counted_qty_micro"] is None and "book_qty_micro" not in x for x in c["lines"])
    view = enter(st, c["id"], [(st["potato"], 11 * KG, False), (st["bottle"], 20 * KG, False)])
    assert view.status_code == 200, view.text
    preview = {x["item_id"]: (x["book_qty_micro"], x["adjustment_qty_micro"], x["adjustment_value_cents"])
               for x in view.json()["lines"]}
    assert preview == {st["potato"]: (10 * KG, KG, 500), st["bottle"]: (24 * KG, -4 * KG, -400)}
    assert view.json()["summary"] == {"lines": 2, "counted": 2, "uncounted": 0, "gain_cents": 500,
                                      "loss_cents": 400, "net_cents": 100, "late_cents": 0}
    p = post(st, c["id"])
    assert p.status_code == 200, p.text
    assert p.json()["status"] == "posted" and p.json()["summary"]["gain_cents"] == 500
    assert {x["item_id"]: (x["book_qty_micro"], x["adjustment_qty_micro"], x["adjustment_value_cents"])
            for x in p.json()["lines"]} == preview
    assert stock(st, st["potato"]) == (11 * KG, 5_500) and stock(st, st["bottle"]) == (20 * KG, 2_000)
    assert (moves(st, "count_gain"), moves(st, "count_loss")) == (1, 1)
    assert cogs(st) == 0
    assert audits(st, "stock.count.posted") == [{"count": c["id"], "warehouse": st["wh"], "as_of": c["as_of"],
                                                 "counted": 2, "gain_cents": 500, "loss_cents": 400}]
    listed = st["m"].get("/api/v1/inventory/counts").json()
    assert [(x["id"], x["status"], x["gain_cents"], x["loss_cents"]) for x in listed] == [(c["id"], "posted", 500, 400)]
    recon_ok(st)


def test_blind_view_hides_book_quantities_and_differences(st):
    c = new_count(st).json()
    enter(st, c["id"], [(st["potato"], 9 * KG, False)])
    blind = st["m"].get(f"/api/v1/inventory/counts/{c['id']}?blind=true").json()
    assert blind["blind"] is True and "gain_cents" not in blind["summary"]
    assert all(set(x) == {"item_id", "sku", "name", "uom", "counted_qty_micro", "confirm_zero", "counted_at",
                          "group", "packs", "barcodes"}
               for x in blind["lines"])
    seen = st["m"].get(f"/api/v1/inventory/counts/{c['id']}").json()
    assert next(x for x in seen["lines"] if x["item_id"] == st["potato"])["book_qty_micro"] == 10 * KG


def test_uncounted_items_do_not_change(st):
    c = new_count(st).json()
    enter(st, c["id"], [(st["potato"], 9 * KG, False)])
    p = post(st, c["id"]).json()
    assert p["summary"]["uncounted"] == 1
    bottle = next(x for x in p["lines"] if x["item_id"] == st["bottle"])
    assert bottle["counted_qty_micro"] is None and bottle["adjustment_qty_micro"] is None
    assert stock(st, st["bottle"]) == (24 * KG, 2_400) and stock(st, st["potato"]) == (9 * KG, 4_500)


def test_a_counted_zero_needs_confirmation(st):
    c = new_count(st).json()
    enter(st, c["id"], [(st["bottle"], 0, False)])
    r = post(st, c["id"])
    assert r.status_code == 422 and str(st["bottle"]) in r.text
    assert moves(st, "count_loss") == 0
    assert st["m"].get(f"/api/v1/inventory/counts/{c['id']}").json()["status"] == "draft"
    enter(st, c["id"], [(st["bottle"], 0, True)])
    assert post(st, c["id"]).status_code == 200
    assert stock(st, st["bottle"]) == (0, 0)
    recon_ok(st)


def test_a_sale_after_the_count_moment_is_not_lost(st):
    """Counted 9.5 kg at 10:00. At 10:05 two soups (0.4 kg) are sold and consumed before posting.
    Book at 10:00 was 10 kg -> loss 0.5 kg; the shelf now has 9.5 - 0.4 = 9.1 kg. (Typed in from paper later.)"""
    c = new_count(st, as_of=st["clock"].at).json()
    st["clock"].at += timedelta(minutes=5)
    sell(st, [("SUPP", 2)])
    run(st)
    assert stock(st, st["potato"])[0] == 9_600_000
    enter(st, c["id"], [(st["potato"], 9_500_000, False)])
    p = post(st, c["id"])
    assert p.status_code == 200, p.text
    line = next(x for x in p.json()["lines"] if x["item_id"] == st["potato"])
    assert (line["book_qty_micro"], line["adjustment_qty_micro"], line["adjustment_value_cents"]) == (
        10 * KG, -500_000, -250)
    assert stock(st, st["potato"]) == (9_100_000, 4_550)
    recon_ok(st)


def test_goods_sold_before_their_shelf_is_counted_are_not_missing(st):
    """The count starts at 10:00 with 24 bottles. At 10:05 two are sold. At 10:10 the shelf is counted: 22.
    Nothing is missing, so nothing may be booked and 22 stay in stock."""
    c = new_count(st).json()
    st["clock"].at += timedelta(minutes=5)
    sell(st, [("COLA", 2)])
    run(st)
    st["clock"].at += timedelta(minutes=5)
    assert enter(st, c["id"], [(st["bottle"], 22 * KG, False)]).status_code == 200
    p = post(st, c["id"])
    assert p.status_code == 200, p.text
    assert (p.json()["summary"]["loss_cents"], stock(st, st["bottle"])[0] // KG) == (0, 22)
    recon_ok(st)


def test_goods_sold_after_their_shelf_was_counted_leave_the_counted_number(st):
    """The other order: the shelf is counted first (24 - 1 broken = 23), then two are sold: 21 are left."""
    c = new_count(st).json()
    st["clock"].at += timedelta(minutes=5)
    enter(st, c["id"], [(st["bottle"], 23 * KG, False)])
    st["clock"].at += timedelta(minutes=5)
    sell(st, [("COLA", 2)])
    run(st)
    enter(st, c["id"], [(st["bottle"], 23 * KG, False)])     # sent once more unchanged: counted then, not now
    p = post(st, c["id"]).json()
    assert (p["summary"]["loss_cents"], stock(st, st["bottle"])[0] // KG) == (BOTTLE_NET, 21)
    recon_ok(st)


def test_a_recount_is_compared_with_the_book_of_its_own_moment(st):
    c = new_count(st).json()
    enter(st, c["id"], [(st["bottle"], 20 * KG, False)])     # a mistake
    st["clock"].at += timedelta(minutes=5)
    sell(st, [("COLA", 2)])
    run(st)
    st["clock"].at += timedelta(minutes=5)
    enter(st, c["id"], [(st["bottle"], 22 * KG, False)])
    p = post(st, c["id"]).json()
    assert (p["summary"]["loss_cents"], p["summary"]["gain_cents"], stock(st, st["bottle"])[0] // KG) == (0, 0, 22)


def test_the_draft_shows_the_same_difference_that_is_booked(st):
    c = new_count(st).json()
    st["clock"].at += timedelta(minutes=5)
    sell(st, [("COLA", 2)])
    run(st)
    st["clock"].at += timedelta(minutes=5)
    enter(st, c["id"], [(st["bottle"], 21 * KG, False)])
    keys = ("book_qty_micro", "adjustment_qty_micro", "adjustment_value_cents")
    shown, booked = ({x["item_id"]: [x[k] for k in keys] for x in d["lines"]}[st["bottle"]] for d in (
        st["m"].get(f"/api/v1/inventory/counts/{c['id']}").json(), post(st, c["id"]).json()))
    assert shown == booked == [22 * KG, -1 * KG, -BOTTLE_NET]


def test_a_sale_before_the_shelf_was_counted_must_be_in_stock_first(st):
    c = new_count(st).json()
    st["clock"].at += timedelta(minutes=5)
    sell(st, [("COLA", 2)])                                  # the worker has not run
    st["clock"].at += timedelta(minutes=5)
    enter(st, c["id"], [(st["bottle"], 22 * KG, False)])
    assert st["m"].get(f"/api/v1/inventory/counts/{c['id']}").json()["pending_stock_events"] == 1
    r = post(st, c["id"])
    assert (r.status_code, r.json()["error"]) == (409, "pending_stock_events")
    run(st)
    assert post(st, c["id"]).status_code == 200
    assert stock(st, st["bottle"])[0] == 22 * KG


@pytest.mark.parametrize("newer_first", [False, True])
def test_two_counts_of_one_warehouse_book_one_difference_once(st, newer_first):
    """Two people count the same shelf (22 of 24) at 10:05 and 10:10: two are missing, not four, whichever count is
    confirmed first. Goods only one of them counted are never in the way."""
    first, second = new_count(st).json(), new_count(st).json()
    st["clock"].at += timedelta(minutes=5)
    enter(st, first["id"], [(st["bottle"], 22 * KG, False)])
    st["clock"].at += timedelta(minutes=5)
    enter(st, second["id"], [(st["bottle"], 22 * KG, False), (st["potato"], 9 * KG, False)])
    st["clock"].at += timedelta(minutes=5)
    if newer_first:
        assert post(st, second["id"]).status_code == 200
        r = post(st, first["id"])
        assert (r.status_code, r.json()["error"]) == (409, "count_order")
    else:
        assert post(st, first["id"]).status_code == 200
        assert post(st, second["id"]).status_code == 200
    assert (stock(st, st["bottle"])[0], stock(st, st["potato"])[0]) == (22 * KG, 9 * KG)
    recon_ok(st)


def test_an_unbooked_sale_before_the_count_moment_blocks_posting_until_the_worker_ran(st):
    sell(st, [("SUPP", 2)])                                          # 10:00, not consumed yet
    st["clock"].at += timedelta(minutes=5)
    c = new_count(st).json()
    enter(st, c["id"], [(st["potato"], 9_600_000, False)])
    blocked = post(st, c["id"])
    assert blocked.status_code == 409 and blocked.json()["error"] == "pending_stock_events", blocked.text
    assert moves(st, "count_loss") == 0 and moves(st, "count_gain") == 0
    run(st)
    p = post(st, c["id"])
    assert p.status_code == 200, p.text
    line = next(x for x in p.json()["lines"] if x["item_id"] == st["potato"])
    assert (line["book_qty_micro"], line["adjustment_qty_micro"]) == (9_600_000, 0)
    assert stock(st, st["potato"]) == (9_600_000, 4_800)
    recon_ok(st)


def test_a_draft_says_that_sales_are_still_on_their_way_so_its_differences_are_not_final(st):
    sell(st, [("SUPP", 2)])                                          # 0.4 kg, not consumed yet
    st["clock"].at += timedelta(minutes=5)
    cid = new_count(st, as_of=st["clock"].at).json()["id"]
    sell(st, [("SUPP", 1)])                                          # same instant as the count: belongs to it
    st["clock"].at += timedelta(minutes=5)
    sell(st, [("SUPP", 1)])                                          # after the count: not its business
    enter(st, cid, [(st["potato"], 9_400_000, False)])

    def draft(blind=False):
        d = st["m"].get(f"/api/v1/inventory/counts/{cid}{'?blind=true' if blind else ''}").json()
        line = next(x for x in d["lines"] if x["item_id"] == st["potato"])
        return d["pending_stock_events"], line.get("adjustment_qty_micro")

    assert draft() == (2, -600_000)                                  # looks like a loss, and says why it is not
    assert draft(blind=True) == (2, None)                            # a blind count still hides the book
    run(st)
    assert draft() == (0, 0)
    assert post(st, cid).json()["pending_stock_events"] == 0
    recon_ok(st)


def test_a_sale_after_the_count_moment_does_not_block_posting(st):
    c = new_count(st, as_of=st["clock"].at).json()
    st["clock"].at += timedelta(minutes=5)
    sell(st, [("SUPP", 1)])                                          # after as_of, not consumed yet
    enter(st, c["id"], [(st["potato"], 10 * KG, False)])
    assert post(st, c["id"]).status_code == 200
    run(st)
    assert stock(st, st["potato"]) == (9_800_000, 4_900)
    recon_ok(st)


def test_the_adjustment_is_dated_at_the_count_moment_not_the_posting(st):
    """Counted at 10:00, posted at 10:30: the loss belongs to 10:00, so a count at 10:15 already
    starts from the corrected quantity."""
    t0 = st["clock"].at
    c = new_count(st).json()
    enter(st, c["id"], [(st["potato"], 9 * KG, False), (st["bottle"], 25 * KG, False)])
    st["clock"].at = t0 + timedelta(minutes=30)
    assert post(st, c["id"]).status_code == 200
    with st["app"].state.session_factory() as s:
        ats = s.scalars(select(StockMovement.created_at).where(StockMovement.kind.in_(("count_loss", "count_gain")))).all()
    assert len(ats) == 2 and {a.replace(tzinfo=None) for a in ats} == {t0.replace(tzinfo=None)}
    mid = new_count(st, as_of=t0 + timedelta(minutes=15)).json()
    view = enter(st, mid["id"], [(st["potato"], 9 * KG, False)]).json()
    line = next(x for x in view["lines"] if x["item_id"] == st["potato"])
    assert (line["book_qty_micro"], line["adjustment_qty_micro"]) == (9 * KG, 0)


def test_posting_twice_books_once(st):
    c = new_count(st).json()
    enter(st, c["id"], [(st["potato"], 9 * KG, False)])
    first, again = post(st, c["id"]), post(st, c["id"])
    assert (first.status_code, again.status_code) == (200, 200)
    assert moves(st, "count_loss") == 1 and len(audits(st, "stock.count.posted")) == 1
    assert stock(st, st["potato"]) == (9 * KG, 4_500)
    assert enter(st, c["id"], [(st["potato"], 8 * KG, False)]).status_code == 409   # posted: frozen
    assert st["m"].post(f"/api/v1/inventory/counts/{c['id']}/cancel").status_code == 409


def test_parallel_posts_of_one_count_book_once(st):
    from concurrent.futures import ThreadPoolExecutor

    c = new_count(st).json()
    enter(st, c["id"], [(st["potato"], 9 * KG, False)])
    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = sorted(f.result().status_code for f in [pool.submit(post, st, c["id"]) for _ in range(4)])
    assert codes == [200, 200, 200, 200], codes
    assert moves(st, "count_loss") == 1 and stock(st, st["potato"]) == (9 * KG, 4_500)
    recon_ok(st)


def test_parallel_posts_of_two_counts_of_one_warehouse_are_ordered(st, monkeypatch):
    """Counts at 09:59 (9 kg) and 10:00 (8 kg). Whatever order the posts land in, the later count
    wins: either both post in order, or the earlier one is refused (count_order). A pause after the
    warehouse lock makes the two posts overlap, so only that lock keeps them apart."""
    import time
    from concurrent.futures import ThreadPoolExecutor

    from axar_pos import inventory

    real = inventory._pending_stock_events
    monkeypatch.setattr(inventory, "_pending_stock_events", lambda *a: (time.sleep(0.3), real(*a))[1])

    early = new_count(st, as_of=st["clock"].at - timedelta(minutes=1)).json()
    late = new_count(st).json()
    enter(st, early["id"], [(st["potato"], 9 * KG, False)])
    enter(st, late["id"], [(st["potato"], 8 * KG, False)])
    with ThreadPoolExecutor(max_workers=2) as pool:
        e, l = pool.submit(post, st, early["id"]), pool.submit(post, st, late["id"])
        codes = (e.result().status_code, l.result().status_code)
    assert codes in ((200, 200), (409, 200)), codes
    assert stock(st, st["potato"]) == (8 * KG, 4_000)
    recon_ok(st)


def test_count_moment_must_be_after_the_last_posted_count_and_not_in_the_future(st):
    now = st["clock"].at
    assert new_count(st, as_of=now + timedelta(minutes=1)).status_code == 422
    older = new_count(st, as_of=now - timedelta(hours=1)).json()
    c = new_count(st).json()
    enter(st, c["id"], [(st["potato"], 9 * KG, False)])
    enter(st, older["id"], [(st["potato"], 5 * KG, False)])
    assert post(st, c["id"]).status_code == 200
    again = new_count(st, as_of=now)
    assert again.status_code == 409 and again.json()["error"] == "count_order"
    assert new_count(st, as_of=now - timedelta(minutes=5)).status_code == 409
    late = post(st, older["id"])                                     # drafted before, now behind the posted one
    assert late.status_code == 409 and late.json()["error"] == "count_order"
    assert stock(st, st["potato"]) == (9 * KG, 4_500)
    st["clock"].at += timedelta(minutes=1)
    assert new_count(st).status_code == 201


def test_a_cancelled_count_cannot_be_changed_or_posted(st):
    c = new_count(st).json()
    assert st["m"].post(f"/api/v1/inventory/counts/{c['id']}/cancel").json()["status"] == "cancelled"
    assert enter(st, c["id"], [(st["potato"], 9 * KG, False)]).status_code == 409
    assert post(st, c["id"]).status_code == 409
    assert stock(st, st["potato"]) == (10 * KG, POT_NET)


def test_count_input_is_validated(st):
    c = new_count(st).json()
    assert enter(st, c["id"], [(st["potato"], -1, False)]).status_code == 422
    assert enter(st, c["id"], [(st["potato"], KG, False), (st["potato"], KG, False)]).status_code == 422
    assert enter(st, c["id"], [(99_999, KG, False)]).status_code == 404
    assert st["m"].get("/api/v1/inventory/counts/nope").status_code == 404
    assert st["m"].post("/api/v1/inventory/counts", {"warehouse_id": 99_999}).status_code == 404
    enter(st, c["id"], [(st["potato"], KG, False)])
    enter(st, c["id"], [(st["potato"], None, False)])               # cleared again: not counted
    assert post(st, c["id"]).json()["summary"]["counted"] == 0
    assert stock(st, st["potato"]) == (10 * KG, POT_NET)


def test_another_company_does_not_see_the_counts(st, b):
    c = new_count(st).json()
    other = b.as_role("manager")
    assert other.get(f"/api/v1/inventory/counts/{c['id']}").status_code == 404
    assert other.post(f"/api/v1/inventory/counts/{c['id']}/post").status_code == 404
    assert other.get("/api/v1/inventory/counts").json() == []
    assert write_off(st, [{"item_id": st["potato"], "qty_micro": KG}], who=other).status_code == 404


def test_reconciliation_catches_a_document_that_disagrees_with_its_movements(st):
    from axar_pos.models import StockCount, StockWriteOff

    w = write_off(st, [{"item_id": st["potato"], "qty_micro": KG}]).json()
    c = new_count(st).json()
    enter(st, c["id"], [(st["potato"], 8 * KG, False)])
    post(st, c["id"])
    recon_ok(st)
    with st["app"].state.session_factory() as s:
        s.get(StockWriteOff, w["id"]).value_cents += 1
        s.get(StockCount, c["id"]).loss_cents += 1
        s.commit()
    inv = st["m"].get("/api/v1/inventory/reconciliation").json()
    assert not inv["ok"]
    assert {m.get("write_off") or m.get("stock_count") for m in inv["mismatches"]} == {w["id"], c["id"]}


# --------------------------------------------- valuation rule and service-layer guards (18.12)


def test_a_gain_after_two_purchase_prices_is_valued_at_the_moving_average_not_the_last_price(st):
    """24 bottles at 100 + 12 bottles at 200 -> average 4800 / 36 = 133.33 cents; one bottle too
    many found is worth 133, not 200 (the last price) - ADR-0011 weighted average."""
    deliver(st, doc_no="SL-2", qty=KG, net=500, extra_lines=[
        {"item_id": st["bottle"], "qty_micro": 12 * KG, "net_cents": 12 * 200, "vat_rate_bp": 2400}])
    assert stock(st, st["bottle"]) == (36 * KG, 4800)
    c = new_count(st).json()["id"]
    view = enter(st, c, [(st["bottle"], 37 * KG, False)])
    assert view.status_code == 200 and view.json()["summary"]["gain_cents"] == 133     # preview = posting
    r = post(st, c)
    assert r.status_code == 200, r.text
    assert r.json()["summary"]["gain_cents"] == 133
    assert stock(st, st["bottle"]) == (37 * KG, 4933)
    recon_ok(st)


def test_a_gain_on_an_empty_shelf_uses_the_last_known_average(st):
    """All bottles written off (balance 0, value 0); the count still finds 2: they come back at
    the last known average 100 each, not at value / quantity of an empty balance."""
    assert write_off(st, [{"item_id": st["bottle"], "qty_micro": 24 * KG}]).status_code == 201
    assert stock(st, st["bottle"]) == (0, 0)
    c = new_count(st).json()["id"]
    view = enter(st, c, [(st["bottle"], 2 * KG, False)])
    assert view.status_code == 200 and view.json()["summary"]["gain_cents"] == 2 * BOTTLE_NET
    r = post(st, c)
    assert r.status_code == 200, r.text
    assert r.json()["summary"]["gain_cents"] == 2 * BOTTLE_NET
    assert stock(st, st["bottle"]) == (2 * KG, 2 * BOTTLE_NET)
    recon_ok(st)


def test_the_service_layer_refuses_what_the_api_schema_also_refuses(st):
    """Money/stock rules live in the domain, not only in the HTTP schema: a caller that skips the
    API (worker, import, CLI) gets the same refusal."""
    from datetime import date, datetime, timezone

    from axar_pos import inventory

    now = datetime(2026, 3, 10, 12, 0, tzinfo=timezone.utc)
    with st["app"].state.session_factory() as s:
        with pytest.raises(inventory.InvalidInventory, match="reason must be one of"):
            inventory.write_off(s, "t-a", warehouse_id=st["wh"], reason="stolen", note=None,
                                lines=[inventory.WriteOffLine(item_id=st["potato"], qty_micro=KG)],
                                key=str(uuid.uuid4()), actor="test", now=now, bdate=date(2026, 3, 10))
    c = new_count(st).json()["id"]
    with st["app"].state.session_factory() as s:
        with pytest.raises(inventory.InvalidInventory, match="cannot be negative"):
            inventory.set_count_lines(s, "t-a", c, [(st["potato"], -KG, False)], now=st["clock"].at)
    assert stock(st, st["potato"]) == (10 * KG, POT_NET) and moves(st, "write_off") == 0


# ---------------------------------------------------- what happened before a count and reached the books after it (F156)


def arrives_late(st, happened, qty=2):
    """The stock effect of a till that sold without a connection: known to the centre only now."""
    with st["app"].state.session_factory() as s:
        bind_tenant(s, "t-a")
        reg = s.scalar(select(Register.id).where(Register.code == "R1", Register.tenant_id == "t-a"))
        cost = inventory.consume_for_sale(s, "t-a", sale_id=str(uuid.uuid4()), register_id=reg,
                                          business_date=happened.date(), lines=[("COLA", qty)], now=happened)
        s.commit()
        return cost


def counted_bottles(st, number):
    c = new_count(st).json()
    enter(st, c["id"], [(st["bottle"], number * KG, number == 0)])
    assert post(st, c["id"]).status_code == 200
    return c["id"]


@pytest.mark.parametrize("left", [22, 24, 0])
def test_a_sale_from_before_the_count_that_arrives_after_it_leaves_the_counted_number(st, left):
    """Two bottles are sold at 10:00 on a till without a connection. At 10:10 the shelf is counted and confirmed.
    The sale arrives at 10:20: the bottles were already gone from the shelf, so what was counted stands."""
    sold = st["clock"].at
    st["clock"].at += timedelta(minutes=10)
    cid = counted_bottles(st, left)
    st["clock"].at += timedelta(minutes=10)
    before = stock(st, st["bottle"])
    assert arrives_late(st, sold) == 2 * BOTTLE_NET                      # it is cost of goods sold all the same
    assert stock(st, st["bottle"]) == before == (left * KG, left * BOTTLE_NET)
    inv = st["m"].get("/api/v1/inventory/reconciliation").json()
    assert (inv["ok"], inv["negative_stock"]) == (True, []), inv
    line = next(x for x in st["m"].get(f"/api/v1/inventory/counts/{cid}").json()["lines"] if x["item_id"] == st["bottle"])
    assert (line["late_qty_micro"], line["late_value_cents"]) == (2 * KG, 2 * BOTTLE_NET)
    assert line["adjustment_qty_micro"] == (left - 24) * KG              # what was confirmed is not rewritten
    with st["app"].state.session_factory() as s:
        assert not s.scalar(select(func.count()).select_from(StockMovement).where(StockMovement.negative_stock))


def test_a_sale_after_the_count_that_arrives_late_still_leaves_the_stock(st):
    counted_bottles(st, 22)
    st["clock"].at += timedelta(minutes=5)
    sold = st["clock"].at
    st["clock"].at += timedelta(minutes=5)
    arrives_late(st, sold)
    assert stock(st, st["bottle"])[0] == 20 * KG and moves(st, "count_gain") == 0


def test_a_late_sale_settles_with_the_first_count_after_it_and_a_later_count_is_untouched(st):
    sold = st["clock"].at
    for number in (22, 21):
        st["clock"].at += timedelta(minutes=10)
        last = counted_bottles(st, number)
    st["clock"].at += timedelta(minutes=10)
    arrives_late(st, sold)
    assert (stock(st, st["bottle"])[0], moves(st, "count_gain")) == (21 * KG, 1)
    lines = st["m"].get(f"/api/v1/inventory/counts/{last}").json()["lines"]
    assert next(x for x in lines if x["item_id"] == st["bottle"])["late_qty_micro"] == 0
    st["clock"].at += timedelta(minutes=10)
    c = new_count(st).json()                                             # and the next count finds nothing wrong
    enter(st, c["id"], [(st["bottle"], 21 * KG, False)])
    assert post(st, c["id"]).json()["summary"]["net_cents"] == 0


@pytest.mark.parametrize("why", ["only another item was counted", "a draft", "cancelled", "not counted"])
def test_only_a_confirmed_number_of_the_same_goods_settles_a_late_sale(st, why):
    sold = st["clock"].at
    st["clock"].at += timedelta(minutes=10)
    c = new_count(st).json()
    item = st["potato"] if why == "only another item was counted" else st["bottle"]
    enter(st, c["id"], [(item, None if why == "not counted" else 10 * KG, False)])
    if why == "cancelled":
        st["m"].post(f"/api/v1/inventory/counts/{c['id']}/cancel")
    elif why != "a draft":
        assert post(st, c["id"]).status_code == 200
    arrives_late(st, sold)
    assert stock(st, st["bottle"])[0] == 22 * KG


def later_doc(st, qty=6, doc_date="2026-03-10"):
    r = st["m"].post("/api/v1/inventory/documents", {
        "supplier_id": st["sup"], "doc_type": "invoice", "doc_no": f"A-{uuid.uuid4().hex[:6]}", "doc_date": doc_date,
        "warehouse_id": st["wh"], "freight_cents": 0, "matches_document_id": None,
        "lines": [{"item_id": st["bottle"], "qty_micro": qty * KG, "net_cents": qty * BOTTLE_NET, "vat_rate_bp": 2400}]})
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.mark.parametrize(("came", "left"), [("before", 30), ("after", 36)])
def test_an_invoice_typed_in_after_the_count_asks_when_the_goods_came(st, came, left):
    """Six bottles arrive. The shelf is counted: 30. Then the invoice is typed in: without the question 36 would be
    in the books although 30 stand on the shelf. If they came after the count, 36 is right."""
    counted_bottles(st, 30)
    st["clock"].at += timedelta(minutes=30)
    doc = later_doc(st)
    [asked] = st["m"].get(f"/api/v1/inventory/documents/{doc}/counted-since").json()
    assert (asked["item_id"], asked["name"]) == (st["bottle"], "Cola pudel")
    r = st["m"].post(f"/api/v1/inventory/documents/{doc}/post")
    assert (r.status_code, r.json()["error"]) == (409, "counted_since")
    assert stock(st, st["bottle"])[0] == 30 * KG
    at = asked["counted_at"] if came == "before" else st["clock"].at.isoformat()
    r = st["m"].post(f"/api/v1/inventory/documents/{doc}/post", {"happened_at": at})
    assert r.status_code == 200, r.text
    assert stock(st, st["bottle"]) == (left * KG, left * BOTTLE_NET)
    recon_ok(st)


def test_an_invoice_dated_after_the_count_or_of_other_goods_asks_nothing(st):
    counted_bottles(st, 24)
    st["clock"].at += timedelta(days=1)
    doc = later_doc(st, doc_date="2026-03-11")
    assert st["m"].get(f"/api/v1/inventory/documents/{doc}/counted-since").json() == []
    assert st["m"].post(f"/api/v1/inventory/documents/{doc}/post").status_code == 200
    assert stock(st, st["bottle"])[0] == 30 * KG
    deliver(st, doc_no="SL-9")                                            # potatoes were not counted


@pytest.mark.parametrize("told", [True, False])
@pytest.mark.parametrize("kind", ["write_off", "transfer", "production"])
def test_a_movement_booked_after_the_count_says_when_it_happened(st, kind, told):
    """Two bottles (or kilos) left before the shelf was counted at 22, and are booked only later."""
    left = st["clock"].at
    st["clock"].at += timedelta(minutes=10)
    c = new_count(st).json()
    enter(st, c["id"], [(st["bottle"], 0, True), (st["potato"], 0, True)])      # nothing is left on the shelf
    assert post(st, c["id"]).status_code == 200
    st["clock"].at += timedelta(minutes=10)
    extra, key = {"happened_at": left.isoformat()} if told else {}, {"Idempotency-Key": str(uuid.uuid4())}
    if kind == "write_off":
        path, body = "write-offs", {"warehouse_id": st["wh"], "reason": "damaged",
                                    "lines": [{"item_id": st["bottle"], "qty_micro": 2 * KG}]}
    elif kind == "transfer":
        loc = next(r for r in st["a"].get("/api/v1/registers").json() if r["code"] == "R1")["location"]["id"]
        cold = st["m"].post("/api/v1/inventory/warehouses", {"location_id": loc, "code": "W2", "name": "Külm"}).json()["id"]
        path, body = "transfers", {"from_warehouse_id": st["wh"], "to_warehouse_id": cold,
                                   "lines": [{"item_id": st["bottle"], "qty_micro": 2 * KG}]}
    else:
        soup = st["m"].post("/api/v1/inventory/items", {"sku": "SOUP", "name": "Supp", "kind": "finished", "uom": "l"}).json()["id"]
        assert st["m"].post("/api/v1/inventory/recipes", {"output_item_id": soup, "valid_from": "2026-01-01", "yield_micro": KG,
                                                          "lines": [{"item_id": st["potato"], "qty_micro": 2 * KG}]}).status_code == 201
        path, body = "production", {"output_item_id": soup, "warehouse_id": st["wh"], "batches": 1}
    r = st["m"].post(f"/api/v1/inventory/{path}", {**body, **extra}, key)
    item = st["potato"] if kind == "production" else st["bottle"]
    if kind == "transfer" and not told:
        assert r.status_code == 422                                       # there is nothing to move now
        return
    assert r.status_code == 201, r.text
    assert stock(st, item)[0] == (0 if told else -2 * KG)
    again = st["m"].post(f"/api/v1/inventory/{path}", {**body, **extra}, key)
    assert (again.status_code, stock(st, item)[0]) == (200, 0 if told else -2 * KG)
    recon_ok(st, "ok" if told else "warning") if kind != "production" or told else None


def test_the_moment_of_a_movement_is_not_in_the_future_nor_long_ago_and_has_a_zone(st):
    line = {"warehouse_id": st["wh"], "reason": "damaged", "lines": [{"item_id": st["bottle"], "qty_micro": KG}]}
    now = st["clock"].at
    for at in ((now + timedelta(minutes=1)).isoformat(), (now - timedelta(days=93)).isoformat(),
               now.replace(tzinfo=None).isoformat()):
        r = st["m"].post("/api/v1/inventory/write-offs", {**line, "happened_at": at}, {"Idempotency-Key": str(uuid.uuid4())})
        assert r.status_code == 422, (at, r.text)
    assert stock(st, st["bottle"])[0] == 24 * KG
