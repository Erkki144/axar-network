"""AION 20:29 (#198, blocking): sale -> refund back into stock -> late supplier invoice (SQLite + PostgreSQL).

A sealed resale item (one bottle = one unit, origin provable): delivery note 10 pcs / € 10.00, the till
sells some, part of them comes back into stock with a refund ("restock", #48), then the supplier's
invoice says € 20.00. The bottles that came back are the delivery note's own bottles: their share of the
difference belongs in stock, not in COGS. A refund that only gives money back (or writes the goods off)
does not bring any bottle back. When it is not provable which bottles came back (the sale took mixed
stock), that share stays an open price variance - never a guess.

Every case checks the stock and the invoice's three effects (stock, COGS, open variance) against
hand-computed values, and the reconciliation.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from axar_pos import worker
from axar_pos.models import PriceVariance, Product, StockMovement
from test_inventory import KG

PCS = KG                                   # 1 pcs = 1_000_000 micro
NOTE = 1_000                               # € 10.00 for 10 pcs -> € 1.00 each
INVOICE = 2_000                            # € 20.00 in the end -> € 1.00 more each


@pytest.fixture
def k(a, app, settings):
    m = a.as_role("manager")
    with app.state.session_factory() as s:
        s.add(Product(tenant_id="t-a", sku="COLA", name="Cola 0,5 l", price_cents=250))
        s.commit()
    loc = next(r for r in a.get("/api/v1/registers").json() if r["code"] == "R1")["location"]["id"]
    wh = m.post("/api/v1/inventory/warehouses", {"location_id": loc, "code": "W1", "name": "Ladu", "is_default": True})
    bot = m.post("/api/v1/inventory/items", {"sku": "BOTTLE", "name": "Cola pudel", "kind": "resale", "uom": "pcs"})
    sup = m.post("/api/v1/inventory/suppliers", {"code": "JOOK", "name": "Joogid OÜ"})
    k = {"a": a, "m": m, "app": app, "settings": settings, "wh": wh.json()["id"], "bottle": bot.json()["id"],
         "sup": sup.json()["id"]}
    assert m.post("/api/v1/inventory/sell-item", {"product_id": a.product_id("COLA"),
                                                  "item_id": k["bottle"]}).status_code == 200
    a.open_drawer(10_000)
    return k


def doc(k, no, qty, net, doc_type="delivery_note", matches=None):
    r = k["m"].post("/api/v1/inventory/documents", {
        "supplier_id": k["sup"], "doc_type": doc_type, "doc_no": no, "doc_date": "2026-03-10",
        "warehouse_id": k["wh"], "freight_cents": 0, "matches_document_id": matches,
        "lines": [{"item_id": k["bottle"], "qty_micro": qty, "net_cents": net, "vat_rate_bp": 2400}]})
    assert r.status_code == 201, r.text
    p = k["m"].post(f"/api/v1/inventory/documents/{r.json()['id']}/post")
    assert p.status_code == 200, p.text
    return r.json()["id"]


def run(k):
    worker.run_once(k["app"].state.request_factory, k["settings"], "t")


def sell(k, n):
    r = k["a"].sell([("COLA", n)], 250 * n)
    assert r.status_code == 201, r.text
    run(k)
    return r.json()["id"]


def refund(k, sale, n, disposition="restock"):
    body = {"register_id": k["a"].register_id(), "reason": "klient tagastas",
            "lines": [{"line_no": 1, "quantity": n, "disposition": disposition,
                       **({"waste_reason": "katki"} if disposition == "waste" else {})}]}
    r = k["m"].post(f"/api/v1/sales/{sale}/refunds", body, headers={"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text
    run(k)
    run(k)                                                   # a redelivered event changes nothing


def stock(k):
    x = next(x for x in k["m"].get("/api/v1/inventory/stock").json() if x["item_id"] == k["bottle"])
    return x["qty_micro"] // PCS, x["value_cents"]


def effects(k, invoice):
    """(to stock, to COGS, open variance) written by the invoice; total COGS; reconciliation is ok."""
    with k["app"].state.session_factory() as s:
        mv = s.execute(select(func.coalesce(func.sum(StockMovement.value_cents), 0),
                              func.coalesce(func.sum(StockMovement.cogs_cents), 0))
                       .where(StockMovement.ref_id == invoice)).one()
        var = s.scalar(select(func.coalesce(func.sum(PriceVariance.amount_cents), 0))
                       .where(PriceVariance.document_id == invoice))
    r = k["m"].get("/api/v1/inventory/reconciliation").json()
    assert r["ok"], r
    return (int(mv[0]), int(mv[1]), int(var)), r["cogs_cents"]


def test_all_sold_bottles_came_back_so_the_whole_difference_is_stock(k):
    note = doc(k, "SL-1", 10 * PCS, NOTE)
    sale = sell(k, 10)
    refund(k, sale, 10)
    assert stock(k) == (10, 1_000)
    inv = doc(k, "ARVE-1", 10 * PCS, INVOICE, "invoice", note)
    assert stock(k) == (10, 2_000)                                  # AION: ladu 10 tk / 20 €
    assert effects(k, inv) == ((1_000, 0, 0), 0)                    # COGS 0 €, open 0 €


def test_six_sold_two_back_the_difference_splits_by_the_bottles_where_they_are(k):
    note = doc(k, "SL-1", 10 * PCS, NOTE)
    sale = sell(k, 6)
    refund(k, sale, 2)
    inv = doc(k, "ARVE-1", 10 * PCS, INVOICE, "invoice", note)
    assert stock(k) == (6, 1_200)                                   # AION: ladu 6 tk / 12 €
    assert effects(k, inv) == ((600, 400, 0), 800)                  # COGS 6 - 2 + 4 = 8 €


def test_a_cheaper_invoice_follows_the_returned_bottles_too(k):
    note = doc(k, "SL-1", 10 * PCS, NOTE)
    sale = sell(k, 6)
    refund(k, sale, 2)
    inv = doc(k, "ARVE-1", 10 * PCS, 800, "invoice", note)          # € 8.00: -0.20 each
    assert stock(k) == (6, 480)
    assert effects(k, inv) == ((-120, -80, 0), 320)                 # COGS 6 - 2 - 0.80 = 3.20 €


def test_returns_in_three_parts_from_two_sales_are_counted_once_each(k):
    note = doc(k, "SL-1", 10 * PCS, NOTE)
    s1 = sell(k, 4)
    s2 = sell(k, 3)
    refund(k, s1, 1)
    refund(k, s2, 2)
    refund(k, s1, 1)
    inv = doc(k, "ARVE-1", 10 * PCS, INVOICE, "invoice", note)
    assert stock(k) == (7, 1_400)                                   # 3 left + 4 back
    assert effects(k, inv) == ((700, 300, 0), 600)                  # 3 still sold: 3 + 3 €


def test_money_back_or_write_off_does_not_bring_a_bottle_back(k):
    note = doc(k, "SL-1", 10 * PCS, NOTE)
    sale = sell(k, 6)
    refund(k, sale, 1, "none")
    refund(k, sale, 1, "waste")
    inv = doc(k, "ARVE-1", 10 * PCS, INVOICE, "invoice", note)
    assert stock(k) == (4, 800)
    assert effects(k, inv)[0] == (400, 600, 0)                      # the 6 sold stay sold


def test_a_bottle_back_from_a_sale_of_mixed_stock_is_an_open_variance_not_a_guess(k):
    doc(k, "SL-0", 2 * PCS, 200)                                    # older bottles were there
    note = doc(k, "SL-1", 10 * PCS, NOTE)
    sale = sell(k, 4)                                               # 2 old + 2 new, or any other mix
    refund(k, sale, 1)                                              # an old or a new bottle?
    inv = doc(k, "ARVE-1", 10 * PCS, INVOICE, "invoice", note)
    (to_stock, to_cogs, open_var), _ = effects(k, inv)
    assert (to_stock, to_cogs, open_var) == (800, 0, 200)           # 8 surely on hand; 2 € not provable
    v = k["m"].get("/api/v1/inventory/price-variances").json()
    assert [(x["amount_cents"], x["reason"]) for x in v] == [(200, "mixed_refund")]


def test_every_bottle_back_from_a_mixed_sale_leaves_nothing_to_guess(k):
    doc(k, "SL-0", 2 * PCS, 200)
    note = doc(k, "SL-1", 10 * PCS, NOTE)
    sale = sell(k, 4)
    for _ in range(4):
        refund(k, sale, 1)                                          # in four parts: all of it is back
    inv = doc(k, "ARVE-1", 10 * PCS, INVOICE, "invoice", note)
    assert stock(k) == (12, 2_200)
    assert effects(k, inv) == ((1_000, 0, 0), 0)


def test_a_bottle_sold_before_the_delivery_and_returned_after_it_is_not_ours(k):
    doc(k, "SL-0", 2 * PCS, 200)
    old = sell(k, 2)                                                # the old stock is gone
    note = doc(k, "SL-1", 10 * PCS, NOTE)
    refund(k, old, 1)                                               # an old bottle comes back
    sale = sell(k, 11)                                              # 10 new + 1 old: mixed
    inv = doc(k, "ARVE-1", 10 * PCS, INVOICE, "invoice", note)
    (to_stock, to_cogs, open_var), _ = effects(k, inv)
    assert stock(k)[0] == 0 and to_stock == 0
    assert to_cogs + open_var == 1_000                              # never lost; the mix decides where
    assert sale


def test_invoice_before_the_refund_brings_the_difference_back_with_the_bottles(k):
    note = doc(k, "SL-1", 10 * PCS, NOTE)
    sale = sell(k, 10)
    inv = doc(k, "ARVE-1", 10 * PCS, INVOICE, "invoice", note)
    assert effects(k, inv) == ((0, 1_000, 0), 2_000)                # all sold: the difference is COGS
    refund(k, sale, 10)
    assert stock(k) == (10, 2_000)
    assert effects(k, inv)[1] == 0


# ---- #198 PRIME 19.12: invoice BEFORE the refund (the late share travels back with the goods) ----

def late_back(k):
    """Cents the refunds have brought back from COGS to stock (movement kind refund_late_cost)."""
    with k["app"].state.session_factory() as s:
        return int(s.scalar(select(func.coalesce(func.sum(StockMovement.value_cents), 0))
                            .where(StockMovement.kind == "refund_late_cost")))


def test_invoice_before_three_partial_refunds_the_last_cent_comes_back_too(k):
    note = doc(k, "SL-1", 3 * PCS, 300)                              # 3 pcs / € 3.00
    sale = sell(k, 3)
    inv = doc(k, "ARVE-1", 3 * PCS, 401, "invoice", note)             # +€ 1.01: not divisible by 3
    assert effects(k, inv) == ((0, 101, 0), 401)
    refund(k, sale, 1)
    assert stock(k) == (1, 134) and late_back(k) == 34                # round(101 * 1/3) = 34
    refund(k, sale, 1)
    assert stock(k) == (2, 267) and late_back(k) == 67                # cumulative (#195): round(101 * 2/3) = 67
    refund(k, sale, 1)
    assert stock(k) == (3, 401) and late_back(k) == 101               # the last bottle takes the rest
    assert effects(k, inv)[1] == 0                                    # nothing left in COGS


def test_a_cheaper_invoice_before_the_refund_takes_its_share_out_of_stock_again(k):
    note = doc(k, "SL-1", 10 * PCS, NOTE)
    sale = sell(k, 10)
    inv = doc(k, "ARVE-1", 10 * PCS, 800, "invoice", note)            # € 8.00: -0.20 each
    assert effects(k, inv) == ((0, -200, 0), 800)
    refund(k, sale, 4)
    assert stock(k) == (4, 320)                                       # 4 x 0.80
    assert effects(k, inv)[1] == 480                                  # 6 x 0.80 still sold
    refund(k, sale, 6)
    assert stock(k) == (10, 800) and effects(k, inv)[1] == 0


def test_invoice_before_refund_from_a_mixed_sale_gives_back_only_what_is_certainly_ours(k):
    doc(k, "SL-0", 2 * PCS, 200)                                      # older bottles were there
    note = doc(k, "SL-1", 10 * PCS, NOTE)
    sale = sell(k, 4)                                                 # 2 old + 2 new (no other way)
    inv = doc(k, "ARVE-1", 10 * PCS, INVOICE, "invoice", note)
    assert effects(k, inv) == ((800, 200, 0), 600)                    # 8 on hand; 2 of ours sold
    refund(k, sale, 1)                                                # an old or a new bottle?
    assert late_back(k) == 0 and effects(k, inv)[1] == 500           # not provable: stays as booked
    refund(k, sale, 3)                                                # now both new ones are surely back
    assert late_back(k) == 200
    assert stock(k) == (12, 2_200) and effects(k, inv)[1] == 0


def test_the_late_share_comes_back_once_and_its_record_is_append_only(k):
    from axar_pos.models import LateCostShare
    from axar_pos.models import AppendOnlyViolation

    note = doc(k, "SL-1", 10 * PCS, NOTE)
    sale = sell(k, 10)
    doc(k, "ARVE-1", 10 * PCS, INVOICE, "invoice", note)
    refund(k, sale, 10)                                               # the consumer runs twice
    run(k)
    assert stock(k) == (10, 2_000) and late_back(k) == 1_000
    with k["app"].state.session_factory() as s:
        rows = s.scalars(select(LateCostShare).order_by(LateCostShare.id)).all()
        assert [(r.refund_id != "", r.qty_micro // PCS, r.amount_cents) for r in rows] == \
            [(False, 10, 1_000), (True, -10, -1_000)]
        rows[0].amount_cents = 0
        with pytest.raises(AppendOnlyViolation):
            s.flush()


def test_refunds_before_and_after_the_invoice_together_bring_everything_back(k):
    note = doc(k, "SL-1", 10 * PCS, NOTE)
    sale = sell(k, 6)
    refund(k, sale, 2)                                                # before the invoice: 4 still sold
    inv = doc(k, "ARVE-1", 10 * PCS, INVOICE, "invoice", note)
    assert effects(k, inv) == ((600, 400, 0), 800)
    refund(k, sale, 3)                                                # after it: 3 of those 4 back
    assert stock(k) == (9, 1_800) and late_back(k) == 300
    refund(k, sale, 1)
    assert stock(k) == (10, 2_000) and effects(k, inv)[1] == 0


@pytest.mark.parametrize(("invoice_net", "delta", "back", "net_stock", "net_cogs"), [
    (5500, 200, -50, 3850, 1650),
    (4500, -200, 50, 3150, 1350),
])
def test_sale_trace_explains_its_late_invoice_without_counting_a_return_twice(
        k, b, invoice_net, delta, back, net_stock, net_cogs):
    note = doc(k, "SL-1", 10 * PCS, 5000)
    sale = sell(k, 4)
    invoice = doc(k, "ARVE-1", 10 * PCS, invoice_net, "invoice", note)

    def trace(sale_id):
        response = k["m"].get(f"/api/v1/admin/trace/sales/{sale_id}")
        assert response.status_code == 200, response.text
        return response.json()["late_cost"]

    assert trace(sale)["current_cogs_cents"] == 2000 + delta
    refund(k, sale, 1)
    cost = trace(sale)
    assert (cost["original_cogs_cents"], cost["invoice_delta_cents"],
            cost["refund_cogs_cents"], cost["current_cogs_cents"]) == (2000, delta, -500 + back, net_cogs)
    assert [(r["document_id"], r["document_no"], r["sale_ref_line"], bool(r["refund_id"]), r["amount_cents"])
            for r in cost["shares"]] == [(invoice, "ARVE-1", 100, False, delta), (invoice, "ARVE-1", 100, True, back)]
    assert stock(k) == (7, net_stock)
    assert net_stock + net_cogs == invoice_net
    assert effects(k, invoice)[1] == net_cogs
    # Another sale of the exact item after the invoice cannot borrow this sale's allocation.
    another = trace(sell(k, 1))
    assert another["shares"] == [] and another["current_cogs_cents"] == invoice_net // 10
    assert b.as_role("manager").get(f"/api/v1/admin/trace/sales/{sale}").status_code == 404
