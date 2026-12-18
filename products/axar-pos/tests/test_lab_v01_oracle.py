"""AXAR LAB V01: PRIME's independent oracle replayed through the real AXAR API (#44, #60).

The expected figures come from ``fixtures/lab/AXAR-LAB-V01.json`` (PRIME, research branch commit
45daa4f, computed outside AXAR). This file only drives AXAR and compares; it never recomputes an
expected value from AXAR's own code.

What AXAR can do today is asserted for real. The parts it cannot do yet are strict xfails that
name the blocker, so they turn red (XPASS) the day the feature lands and the oracle must be wired:
- V01-E02 needs a partial card refund of a mixed cash+card sale (#179, draft);
- V01-E03 card payout with processor fee and an external ledger ACK do not exist in AXAR yet.
Runs on SQLite and PostgreSQL (AXAR_TEST_PG).
"""

from __future__ import annotations

import json
import pathlib
import uuid
from datetime import timedelta

import pytest

from axar_pos import worker
from axar_pos.models import Product
from test_payments import open_bill, pay

ORACLE = json.loads((pathlib.Path(__file__).parent / "fixtures/lab/AXAR-LAB-V01.json").read_text())
IN, EXP = ORACLE["input"], ORACLE["expected"]
UNIT = 1_000_000                                   # qty_micro per piece


def test_the_oracle_is_the_pinned_prime_fixture():
    """Guard against silently editing the oracle to match AXAR."""
    assert ORACLE["id"] == "PRIME-LAB-V01" and ORACLE["schema"] == "axar-pilot-oracle-v0"
    assert (IN["purchase"]["qty"], IN["purchase"]["unit_cost_cents"], IN["sale"]["qty"],
            IN["sale"]["unit_price_cents"]) == (12, 250, 4, 500)
    assert (EXP["d1_sales_cents"], EXP["d1_COGS_cents"], EXP["warehouse_A_qty"], EXP["card_payout_cents"]) == (
        2000, 1000, 9, 450)


@pytest.fixture
def lab(a, app, settings, clock):
    m = a.as_role("manager")
    with app.state.session_factory() as s:
        s.add(Product(tenant_id="t-a", sku="SEALED", name="Pitseeritud kaup", price_cents=IN["sale"]["unit_price_cents"]))
        s.commit()
    loc_a = next(r for r in a.get("/api/v1/registers").json() if r["code"] == "R1")["location"]["id"]
    loc_b = m.post("/api/v1/admin/locations", {"code": "LB", "name": "Koht B"})
    assert loc_b.status_code == 201, loc_b.text
    wh_a = m.post("/api/v1/inventory/warehouses", {"location_id": loc_a, "code": "A-main", "name": "A ladu",
                                                   "is_default": True})
    wh_b = m.post("/api/v1/inventory/warehouses", {"location_id": loc_b.json()["id"], "code": "B-main",
                                                   "name": "B ladu", "is_default": True})
    item = m.post("/api/v1/inventory/items", {"sku": "SEALED-I", "name": "Pitseeritud kaup", "kind": "resale",
                                              "uom": "pcs"})
    sup = m.post("/api/v1/inventory/suppliers", {"code": "SUP", "name": "Tarnija OÜ"})
    assert all(r.status_code == 201 for r in (wh_a, wh_b, item, sup)), (wh_a.text, wh_b.text, item.text, sup.text)
    p = IN["purchase"]
    doc = m.post("/api/v1/inventory/documents", {
        "supplier_id": sup.json()["id"], "doc_type": "delivery_note", "doc_no": "V01-1", "doc_date": "2026-03-10",
        "warehouse_id": wh_a.json()["id"], "freight_cents": 0, "matches_document_id": None,
        "lines": [{"item_id": item.json()["id"], "qty_micro": p["qty"] * UNIT,
                   "net_cents": p["qty"] * p["unit_cost_cents"], "vat_rate_bp": 0}]})      # zero-tax fixture
    assert doc.status_code == 201, doc.text
    assert m.post(f"/api/v1/inventory/documents/{doc.json()['id']}/post").status_code == 200
    r = m.post("/api/v1/inventory/sell-item", {"product_id": a.product_id("SEALED"), "item_id": item.json()["id"]})
    assert r.status_code == 200, r.text
    return {"a": a, "m": m, "app": app, "settings": settings, "clock": clock, "item": item.json()["id"],
            "wh_a": wh_a.json()["id"], "wh_b": wh_b.json()["id"]}


def run(lab):
    worker.run_once(lab["app"].state.request_factory, lab["settings"], "lab-v01")


def stock_by_wh(lab):
    """(qty in pieces, value cents) per warehouse for the lab item."""
    rows = lab["m"].get("/api/v1/inventory/stock").json()
    out = {}
    for x in rows:
        if x["item_id"] == lab["item"]:
            out[x["warehouse_id"]] = (x["qty_micro"] // UNIT, x["value_cents"])
    return {k: out.get(lab[k], (0, 0)) for k in ("wh_a", "wh_b")}


def day_one(lab):
    """Purchase is posted; D1: open drawer, one receipt paid by cash + card, close the drawer."""
    a, s = lab["a"], IN["sale"]
    d = a.open_drawer(IN["opening_drawer_cents"]["D1"])
    total = s["qty"] * s["unit_price_cents"]
    o = open_bill(a, [("SEALED", s["qty"])])
    assert pay(a, o["id"], "card", s["card_cents"], total).status_code == 201
    r = pay(a, o["id"], "cash", s["cash_cents"], total, tendered_cents=s["cash_cents"])
    assert r.status_code == 201, r.text
    sale_id = r.json()["bill"]["sale_id"]
    run(lab)
    closed = a.post(f"/api/v1/drawer/{d['id']}/close", {"counted_cents": EXP["d1_cash_close_cents"]})
    run(lab)                                                                  # drawer.closed
    return sale_id, closed


def test_v01_e01_purchase_and_two_tender_sale_match_the_oracle(lab):
    m = lab["m"]
    assert stock_by_wh(lab) == {"wh_a": (12, 3000), "wh_b": (0, 0)}
    sale_id, closed = day_one(lab)

    assert closed.status_code == 200 and closed.json()["variance_cents"] == 0, closed.text  # 5000 + 1000 cash
    rep = m.get("/api/v1/reports/daily?business_date=2026-03-10").json()
    assert rep["total_cents"] == EXP["d1_sales_cents"]
    assert rep["cash_collected_cents"] == IN["sale"]["cash_cents"]
    assert m.get("/api/v1/inventory/margin?business_date=2026-03-10").json()["cogs_cents"] == EXP["d1_COGS_cents"]
    # V01-E01: inventory 8 units / 2000 cents after day one; B untouched
    assert stock_by_wh(lab) == {"wh_a": (8, 2000), "wh_b": (EXP["warehouse_B_qty"], 0)}
    sale = lab["a"].get(f"/api/v1/sales/{sale_id}").json()
    assert sale["total_cents"] == EXP["d1_sales_cents"]
    rec = m.get("/api/v1/admin/reconciliation").json()
    assert {c["check"] for c in rec["checks"] if c["status"] != "ok"} <= {"R8.books_export"}, rec


@pytest.mark.xfail(strict=True, reason="BLOCKED #179: AXAR refuses any refund of a mixed cash+card sale "
                                       "(test_payments::test_mixed_sale_cannot_be_refunded_in_cash)")
def test_v01_e02_next_day_card_refund_restocks_at_historical_cost(lab):
    m, a = lab["m"], lab["a"]
    sale_id, _ = day_one(lab)
    d1_before = m.get("/api/v1/reports/daily?business_date=2026-03-10").json()
    lab["clock"].at += timedelta(days=1)                                       # D2
    a.open_drawer(IN["opening_drawer_cents"]["D2"])
    rf = m.post(f"/api/v1/sales/{sale_id}/refunds",
                {"register_id": a.register_id(), "reason": "V01 D2",
                 "lines": [{"line_no": 1, "quantity": IN["refund"]["qty"], "disposition": "restock"}]},
                headers={"Idempotency-Key": str(uuid.uuid4())})
    assert rf.status_code == 201, rf.text
    assert (rf.json()["total_cents"], rf.json()["payment_method"]) == (EXP["d2_refund_cents"], "card")
    run(lab)
    assert m.get("/api/v1/reports/daily?business_date=2026-03-10").json() == d1_before   # D1 unchanged
    assert stock_by_wh(lab) == {"wh_a": (EXP["warehouse_A_qty"], EXP["warehouse_A_value_cents"]),
                                "wh_b": (EXP["warehouse_B_qty"], 0)}
    d2 = m.get("/api/v1/inventory/margin?business_date=2026-03-11").json()
    assert d2["cogs_cents"] == -EXP["d2_COGS_reversal_cents"]
    assert a.drawer()["expected_cents"] == EXP["d2_cash_close_cents"]                   # card refund: no cash
