"""#48 / #14: partial restocks of one sale line put back EXACTLY the cost the line took out.

PRIME 18.12 (#60): each partial refund used to round its own share of the line's cost, so three
one-unit restocks of a 1000-cent line put back 999 cents (1001 -> 1002). The ledger then kept a
cent of COGS that no longer existed, or released one that never did. Now each restock is the
rounded cumulative right (all units restocked so far) minus what earlier restocks put back.
Only quantities actually restocked count: a money-only refund ("none") or a write-off ("waste")
in between does not move the split. Runs on SQLite and PostgreSQL (AXAR_TEST_PG).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from axar_pos import worker
from axar_pos.inventory import muldiv
from axar_pos.models import Product, StockMovement
from test_inventory import KG


def run(t):
    worker.run_once(t["app"].state.request_factory, t["settings"], "t")


def setup(a, app, settings, *, units, net, sell=None):
    """`units` bottles delivered for `net` cents in total; `sell` of them (default all) sold on one line."""
    sell = units if sell is None else sell
    m = a.as_role("manager")
    with app.state.session_factory() as s:
        s.add(Product(tenant_id="t-a", sku="COLA", name="Cola 0,5 l", price_cents=250))
        s.commit()
    loc = next(r for r in a.get("/api/v1/registers").json() if r["code"] == "R1")["location"]["id"]
    wh = m.post("/api/v1/inventory/warehouses", {"location_id": loc, "code": "W1", "name": "Ladu",
                                                 "is_default": True}).json()["id"]
    bot = m.post("/api/v1/inventory/items", {"sku": "BOTTLE", "name": "Cola pudel", "kind": "resale",
                                             "uom": "pcs"}).json()["id"]
    sup = m.post("/api/v1/inventory/suppliers", {"code": "FARM", "name": "Hulgi OÜ"}).json()["id"]
    doc = m.post("/api/v1/inventory/documents", {
        "supplier_id": sup, "doc_type": "delivery_note", "doc_no": "SL-1", "doc_date": "2026-03-10",
        "warehouse_id": wh, "freight_cents": 0, "matches_document_id": None,
        "lines": [{"item_id": bot, "qty_micro": units * KG, "net_cents": net, "vat_rate_bp": 2400}]})
    assert doc.status_code == 201, doc.text
    assert m.post(f"/api/v1/inventory/documents/{doc.json()['id']}/post").status_code == 200
    assert m.post("/api/v1/inventory/sell-item", {"product_id": a.product_id("COLA"), "item_id": bot}).status_code == 200
    a.open_drawer(10_000)
    sale = a.sell([("COLA", sell)], sell * 250)
    assert sale.status_code == 201, sale.text
    t = {"a": a, "m": m, "app": app, "settings": settings, "sale": sale.json()["id"], "bottle": bot}
    run(t)
    return t


def refund(t, qty, disposition="restock"):
    body = {"register_id": t["a"].register_id(), "reason": "klient tagastas",
            "lines": [{"line_no": 1, "quantity": qty, "disposition": disposition,
                       **({"waste_reason": "katki"} if disposition == "waste" else {})}]}
    r = t["m"].post(f"/api/v1/sales/{t['sale']}/refunds", body, headers={"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text
    run(t)


def stock(t):
    return next(x for x in t["m"].get("/api/v1/inventory/stock").json() if x["item_id"] == t["bottle"])


def restocked(t):
    with t["app"].state.session_factory() as s:
        return [int(v) for v in s.scalars(select(StockMovement.value_cents).where(
            StockMovement.kind == "refund_restock").order_by(StockMovement.id))]


def out_cost(t, sale=None):
    with t["app"].state.session_factory() as s:
        return -int(s.scalar(select(StockMovement.value_cents).where(
            StockMovement.kind == "sale_consumption", StockMovement.ref_id == (sale or t["sale"]))))


def recon_ok(t):
    rep = t["m"].get("/api/v1/admin/reconciliation").json()
    by = {c["check"]: c for c in rep["checks"]}
    return rep["ok"] and by["R9.stock_consumption"]["status"] == "ok" and by["R10.stock_ledger"]["status"] == "ok"


@pytest.mark.parametrize("units, net, splits, expected", [
    (3, 1000, [1, 1, 1], [333, 334, 333]),      # was 333 + 333 + 333 = 999
    (3, 1001, [1, 1, 1], [334, 333, 334]),      # was 334 + 334 + 334 = 1002
    (3, 1000, [2, 1], [667, 333]),
    (7, 1000, [1, 2, 4], [143, 286, 571]),
    (3, 1, [1, 1, 1], [0, 1, 0]),               # one cent across three units
])
def test_partial_restocks_put_back_exactly_what_the_line_took_out(a, app, settings, units, net, splits, expected):
    t = setup(a, app, settings, units=units, net=net)
    taken = out_cost(t)
    assert taken == net
    for q in splits:
        refund(t, q)
    assert restocked(t) == expected
    assert sum(restocked(t)) == taken                                       # not 999 / 1002
    b = stock(t)
    assert (b["qty_micro"], b["value_cents"]) == (units * KG, net)          # back to the delivery, to the cent
    run(t)                                                                  # redelivery: nothing twice
    assert restocked(t) == expected
    assert recon_ok(t)


def test_every_prefix_is_the_rounded_cumulative_share(a, app, settings):
    """After each restock the running total equals round(cost x restocked / sold): no drift, ever."""
    t = setup(a, app, settings, units=7, net=1000)
    done = 0
    for q in (1, 1, 1, 1, 1, 1, 1):
        refund(t, q)
        done += q
        assert sum(restocked(t)) == muldiv(1000, done, 7)


@pytest.mark.parametrize("other", ["none", "waste"])
def test_only_restocked_quantity_moves_the_split(a, app, settings, other):
    """A money-only refund or a write-off of one unit in between is not "put back": the two
    restocked units get round(1000 x 2 / 3) = 667 together, and one unit's cost stays sold."""
    t = setup(a, app, settings, units=3, net=1000)
    refund(t, 1)
    refund(t, 1, other)
    refund(t, 1)
    assert restocked(t) == [333, 334]
    assert sum(restocked(t)) == muldiv(1000, 2, 3)
    b = stock(t)
    assert (b["qty_micro"], b["value_cents"]) == (2 * KG, 667)
    assert recon_ok(t)


def test_restocks_of_another_sale_never_count(a, app, settings):
    """The cumulative right is per SALE LINE: units of the same item restocked from another sale
    must not shift this sale's split (else sale 2 would get 334 + 333 instead of 333 + 334)."""
    t = setup(a, app, settings, units=6, net=2000, sell=3)                  # 3 of 6 sold: 1000 cents
    first = t["sale"]
    second = t["a"].sell([("COLA", 3)], 750)
    assert second.status_code == 201, second.text
    run(t)
    assert out_cost(t, first) == out_cost(t, second.json()["id"]) == 1000
    refund(t, 1)                                                            # sale 1: 333
    t["sale"] = second.json()["id"]
    refund(t, 1)                                                            # sale 2 starts fresh: 333
    refund(t, 1)                                                            # sale 2: 667 - 333 = 334
    assert restocked(t) == [333, 333, 334]
    assert recon_ok(t)
