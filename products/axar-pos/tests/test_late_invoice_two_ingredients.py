"""F146: a late invoice changes the price of two ingredients of one soup that is already sold.

Both differences reach the same sale line. Each keeps its own share of it, and a refund back into stock brings both back.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from axar_pos.models import LateCostShare, Product
from test_inventory import KG
from test_late_invoice_refund import effects, k, refund, run  # noqa: F401  (fixture)

I = "/api/v1/inventory"


def ok(r, code=(200, 201)):
    assert r.status_code in code, r.text
    return r.json()


def paper(k, no, potato, onion, note=None):  # noqa: F811
    d = ok(k["m"].post(f"{I}/documents", {
        "supplier_id": k["sup"], "doc_type": "invoice" if note else "delivery_note", "doc_no": no, "doc_date": "2026-03-10",
        "warehouse_id": k["wh"], "freight_cents": 0, "matches_document_id": note,
        "lines": [{"item_id": k["potato"], "qty_micro": 10 * KG, "net_cents": potato, "vat_rate_bp": 2400},
                  {"item_id": k["onion"], "qty_micro": 10 * KG, "net_cents": onion, "vat_rate_bp": 2400}]}))
    ok(k["m"].post(f"{I}/documents/{d['id']}/post"))
    return d["id"]


@pytest.fixture
def soup(k):  # noqa: F811
    m = k["m"]
    for name, kind in (("potato", "ingredient"), ("onion", "ingredient"), ("soup", "resale")):
        k[name] = ok(m.post(f"{I}/items", {"name": name, "kind": "finished" if name == "soup" else kind,
                                           "uom": "pcs" if name == "soup" else "kg"}))["id"]
    with k["app"].state.session_factory() as s:
        s.add(Product(tenant_id="t-a", sku="SUPP", name="Supp purgis", price_cents=500))
        s.commit()
    ok(m.post(f"{I}/recipes", {"output_item_id": k["soup"], "yield_micro": 10 * KG, "valid_from": "2026-01-01",
                               "lines": [{"item_id": k["potato"], "qty_micro": 10 * KG}, {"item_id": k["onion"], "qty_micro": 10 * KG}]}))
    ok(m.post(f"{I}/sell-item", {"product_id": k["a"].product_id("SUPP"), "item_id": k["soup"]}))
    k["note"] = paper(k, "SL-1", 1_000, 500)
    ok(m.post(f"{I}/production", {"output_item_id": k["soup"], "warehouse_id": k["wh"], "batches": 1},
              headers={"Idempotency-Key": "soup-batch-1"}))
    return k


def sold(k, n):  # noqa: F811
    r = k["a"].sell([("SUPP", n)], 500 * n)
    assert r.status_code == 201, r.text
    run(k)
    return r.json()["id"]


def test_both_differences_reach_the_sold_soup_and_come_back_with_it(soup):
    k = soup  # noqa: F811
    sale = sold(k, 4)
    inv = paper(k, "ARVE-1", 2_000, 800, k["note"])                    # potatoes +10.00, onions +3.00
    assert effects(k, inv) == ((780, 520, 0), 600 + 520)               # 6 jars in stock, 4 sold
    with k["app"].state.session_factory() as s:
        rows = list(s.scalars(select(LateCostShare).where(LateCostShare.document_id == inv).order_by(LateCostShare.id)))
    assert [(r.qty_micro, r.others_micro, r.amount_cents) for r in rows] == [(4 * KG, 0, 400), (4 * KG, 0, 120)]
    proof = ok(k["m"].get(f"{I}/documents/{inv}/stock-entries?include_cost_evidence=true"))["cost_evidence"]
    assert (proof["status"], proof["difference_cents"], proof["cogs_cents"]) == ("balanced", 1_300, 520)

    refund(k, sale, 1)
    jars = next(x for x in ok(k["m"].get(f"{I}/stock")) if x["item_id"] == k["soup"])
    assert (jars["qty_micro"], jars["value_cents"]) == (7 * KG, 7 * 150 + 780 + 130)       # a quarter of both parts
    refund(k, sale, 3)
    jars = next(x for x in ok(k["m"].get(f"{I}/stock")) if x["item_id"] == k["soup"])
    assert (jars["qty_micro"], jars["value_cents"]) == (10 * KG, 1_500 + 1_300)            # nothing is left in COGS
    assert ok(k["m"].get(f"{I}/reconciliation"))["cogs_cents"] == 0
