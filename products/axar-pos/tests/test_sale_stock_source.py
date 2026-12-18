"""#69 part 1 (AXAR PRIME 17.12): a sale's stock source is decided WHEN THE SALE IS MADE.

Stock is consumed by the outbox worker after the sale commits. Before this change the worker
used the place's warehouse „Müük võtab siit“ as it was when the worker ran, so changing it while
sales were still queued (backlog, blocked consumer, retry) took their stock from the new
warehouse. Expected now: the sale records its warehouse; the worker uses that one, once; a
recorded warehouse that is not at the register's place (or not this company's) stops the
consumer instead of moving the wrong stock. Runs on SQLite and PostgreSQL (AXAR_TEST_PG)."""

from __future__ import annotations

from sqlalchemy import select, update

from axar_pos import events
from axar_pos.models import EventConsumer, Sale, StockMovement
from test_inventory import GROSS_10_NET, KG, deliver, inv, recipe, recon, run_worker  # noqa: F401  (fixture)
from test_payments import bill, open_bill, pay

PORTION = 200_000


def cold_store(inv):
    """A second warehouse at the same place with 5 kg of potatoes; the first one has 10 kg."""
    m = inv["m"]
    loc = next(w for w in m.get("/api/v1/inventory/warehouses").json() if w["id"] == inv["wh"])["location_id"]
    cold = m.post("/api/v1/inventory/warehouses", {"location_id": loc, "code": "KYLM", "name": "Külmladu"}).json()
    body = {"supplier_id": inv["sup"], "doc_type": "delivery_note", "doc_no": "SL-K", "doc_date": "2026-03-10",
            "warehouse_id": cold["id"], "freight_cents": 0, "matches_document_id": None,
            "lines": [{"item_id": inv["potato"], "qty_micro": 5 * KG, "net_cents": 2500, "vat_rate_bp": 2400}]}
    doc = m.post("/api/v1/inventory/documents", body).json()
    assert m.post(f"/api/v1/inventory/documents/{doc['id']}/post").status_code == 200
    return cold["id"]


def make_default(inv, wh):
    r = inv["m"].put(f"/api/v1/inventory/warehouses/{wh}", {"is_default": True})
    assert r.status_code == 200 and r.json()["is_default"] is True, r.text


def potatoes(inv):
    return {x["warehouse_id"]: x["qty_micro"] for x in inv["m"].get("/api/v1/inventory/stock").json()
            if x["item_id"] == inv["potato"]}


def sale_row(inv, sale_id):
    with inv["app"].state.session_factory() as s:
        return s.get(Sale, sale_id)


def consumptions(inv, sale_id):
    with inv["app"].state.session_factory() as s:
        return [(m.ref_line, m.qty_micro) for m in s.scalars(select(StockMovement).where(
            StockMovement.kind == "sale_consumption", StockMovement.ref_id == sale_id))]


def test_cash_sale_keeps_its_warehouse_when_the_place_switches_before_the_worker(a, inv):
    """Sold 2 portions while the first warehouse sells; the manager then switches to the cold
    store before the worker runs. Expected: 0.4 kg leaves the FIRST warehouse, the cold store
    keeps its 5 kg; a sale made after the switch takes from the cold store."""
    deliver(inv)
    cold = cold_store(inv)
    recipe(inv)
    a.open_drawer()
    r = a.sell([("SUPP", 2)], 2 * GROSS_10_NET)
    assert r.status_code == 201, r.text
    first = r.json()["id"]
    assert sale_row(inv, first).stock_warehouse_id == inv["wh"]
    make_default(inv, cold)                                     # before the worker ran
    r = a.sell([("SUPP", 1)], GROSS_10_NET)
    assert r.status_code == 201, r.text
    second = r.json()["id"]
    assert sale_row(inv, second).stock_warehouse_id == cold
    run_worker(inv)
    assert potatoes(inv) == {inv["wh"]: 10 * KG - 2 * PORTION, cold: 5 * KG - PORTION}
    run_worker(inv)                                             # a second pass changes nothing
    assert potatoes(inv) == {inv["wh"]: 10 * KG - 2 * PORTION, cold: 5 * KG - PORTION}
    assert consumptions(inv, first) == [(101, -2 * PORTION)] and consumptions(inv, second) == [(101, -PORTION)]
    recon(inv)


def test_bill_paid_by_card_keeps_its_warehouse(a, inv):
    """Table bill settled by (simulated) card; the place switches warehouses afterwards."""
    deliver(inv)
    cold = cold_store(inv)
    recipe(inv)
    a.open_drawer()
    o = open_bill(a, [("SUPP", 3)])
    total = bill(a, o["id"])["total_cents"]
    assert total == 3 * GROSS_10_NET
    r = pay(a, o["id"], "card", total, total, simulate="approved")
    assert r.status_code == 201, r.text
    sale_id = r.json()["bill"]["sale_id"]
    assert sale_id and sale_row(inv, sale_id).stock_warehouse_id == inv["wh"]
    make_default(inv, cold)
    run_worker(inv)
    assert potatoes(inv) == {inv["wh"]: 10 * KG - 3 * PORTION, cold: 5 * KG}
    recon(inv)


def test_sale_before_the_change_existed_still_uses_the_current_sales_warehouse(a, inv):
    """Sales recorded before migration 0033 have no warehouse: they behave as before."""
    deliver(inv)
    cold = cold_store(inv)
    recipe(inv)
    a.open_drawer()
    sale_id = a.sell([("SUPP", 1)], GROSS_10_NET).json()["id"]
    with inv["app"].state.session_factory() as s:
        s.execute(update(Sale).where(Sale.id == sale_id).values(stock_warehouse_id=None, consumption_planned=False))
        # synthetic legacy row: made before 0033 (and so before 0036 consumption plans)
        s.commit()
    make_default(inv, cold)
    run_worker(inv)
    assert potatoes(inv) == {inv["wh"]: 10 * KG, cold: 5 * KG - PORTION}


def _blocked(inv):
    for _ in range(events.MAX_ATTEMPTS + 1):
        run_worker(inv)
        inv["settings"].clock.at += events.BACKOFF_MAX
    with inv["app"].state.session_factory() as s:
        return s.get(EventConsumer, ("stock.consume", "t-a"))


def test_recorded_warehouse_of_another_place_stops_instead_of_moving_stock(a, inv):
    """Synthetic tamper: the sale points at another place's warehouse. Expected: the stock
    consumer blocks with InvalidInventory (the stored error is only a fingerprint); nothing is consumed anywhere."""
    deliver(inv)
    recipe(inv)
    harbour = inv["m"].post("/api/v1/admin/locations", {"code": "SADAM", "name": "Sadama kohvik"})
    if harbour.status_code != 201:                              # manager may not create places: owner does
        harbour = a.as_role("owner").post("/api/v1/admin/locations", {"code": "SADAM", "name": "Sadama kohvik"})
    assert harbour.status_code == 201, harbour.text
    other = harbour.json()["warehouses"][0]["id"]
    a.open_drawer()
    sale_id = a.sell([("SUPP", 1)], GROSS_10_NET).json()["id"]
    with inv["app"].state.session_factory() as s:
        s.execute(update(Sale).where(Sale.id == sale_id).values(stock_warehouse_id=other))
        s.commit()
    c = _blocked(inv)
    assert c.blocked_at is not None and "InvalidInventory" in c.last_error
    assert potatoes(inv) == {inv["wh"]: 10 * KG}
    assert consumptions(inv, sale_id) == []


def test_recorded_warehouse_of_another_company_stops(a, b, inv):
    """Company B's warehouse id on company A's sale is never used (tenant isolation)."""
    deliver(inv)
    recipe(inv)
    bm = b.as_role("manager")
    bloc = b.get("/api/v1/registers").json()[0]["location"]["id"]
    bw = bm.post("/api/v1/inventory/warehouses", {"location_id": bloc, "code": "BW", "name": "B ladu",
                                                  "is_default": True})
    assert bw.status_code == 201, bw.text
    a.open_drawer()
    sale_id = a.sell([("SUPP", 1)], GROSS_10_NET).json()["id"]
    with inv["app"].state.session_factory() as s:
        s.execute(update(Sale).where(Sale.id == sale_id).values(stock_warehouse_id=bw.json()["id"]))
        s.commit()
    c = _blocked(inv)
    assert c.blocked_at is not None and "InvalidInventory" in c.last_error
    assert potatoes(inv) == {inv["wh"]: 10 * KG}
    assert bm.get("/api/v1/inventory/stock").json() == []
