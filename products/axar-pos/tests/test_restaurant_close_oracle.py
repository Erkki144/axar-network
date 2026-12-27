"""One simulated restaurant shift: source stock, production, tills, count, export.

The fixed expected amounts are independent of AXAR reports and money helpers.
This is application acceptance evidence, not proof of provider or device delivery.
"""
from __future__ import annotations

import csv
import io
from datetime import timedelta
from decimal import Decimal

from axar_pos.models import Product
from test_e2e_chain_reconciliation import by_check, day, recon  # noqa: F401 (fixture)
from test_inventory import KG, run_worker


def test_restaurant_close_balances_inventory_drawers_and_export(day, app, clock):
    a, m, inv = day["a"], day["m"], day["inv"]
    wh, raw = inv["wh"], inv["potato"]

    def ok(response, code=200):
        assert response.status_code == code, response.text
        return response.json()

    with app.state.session_factory() as s:
        s.add(Product(tenant_id="t-a", sku="BATCH-SOUP", name="Päevasupp partiist", price_cents=1240))
        s.commit()

    # Of the 10 kg originally received for 5,000 cents, make ten ready portions
    # from 2 kg worth 1,000 cents. Bad retries must not repeat production.
    finished = ok(m.post("/api/v1/inventory/items", {
        "sku": "READY-SOUP", "name": "Valmis supp", "kind": "finished", "uom": "pcs",
    }), 201)["id"]
    ok(m.post("/api/v1/inventory/recipes", {
        "output_item_id": finished, "valid_from": "2026-01-01", "yield_micro": 10 * KG,
        "lines": [{"item_id": raw, "qty_micro": 2 * KG}],
    }), 201)
    production = {"output_item_id": finished, "warehouse_id": wh, "batches": 1}
    key = {"Idempotency-Key": "restaurant-close-production"}
    made = m.post("/api/v1/inventory/production", production, key)
    assert made.status_code in {200, 201}, made.text
    replayed = m.post("/api/v1/inventory/production", production, key)
    assert replayed.status_code in {200, 201}, replayed.text
    assert replayed.json() == made.json() and made.json()["cost_cents"] == 1000
    ok(m.post("/api/v1/inventory/sell-item", {"product_id": a.product_id("BATCH-SOUP"), "item_id": finished}))

    # An additional cash sale of four portions and a money-only refund of one.
    # Prepared food is not returned to stock merely because cash is refunded.
    sale = ok(a.sell([("BATCH-SOUP", 4)], 5000, key="restaurant-close-sale"), 201)
    assert sale["total_cents"] == 4960
    assert ok(m.refund(sale["id"], [(1, 1)], key="restaurant-close-refund"), 201)["total_cents"] == 1240
    run_worker(inv)
    run_worker(inv)

    def stock(item):
        row = next(x for x in ok(m.get("/api/v1/inventory/stock"))
                   if x["item_id"] == item and x["warehouse_id"] == wh)
        return row["qty_micro"], row["value_cents"]

    assert stock(raw) == (7 * KG, 3500)
    assert stock(finished) == (6 * KG, 600)

    # Count five portions, one fewer than the ledger. Post the same count
    # twice: one 100-cent count loss, not an extra sale or a second write-down.
    clock.at += timedelta(minutes=1)
    count = ok(m.post("/api/v1/inventory/counts", {"warehouse_id": wh, "note": "Vahetuse lõpp"}), 201)
    path = f"/api/v1/inventory/counts/{count['id']}"
    ok(m.put(path + "/lines", {"lines": [
        {"item_id": raw, "counted_qty_micro": 7 * KG, "confirm_zero": False},
        {"item_id": finished, "counted_qty_micro": 5 * KG, "confirm_zero": False},
        {"item_id": day["bun"], "counted_qty_micro": 16 * KG, "confirm_zero": False},
    ]}))
    posted = ok(m.post(path + "/post"))
    assert posted["status"] == "posted" and posted["summary"]["loss_cents"] == 100
    assert ok(m.post(path + "/post")) == posted

    raw_close, finished_close, bun_close = stock(raw), stock(finished), stock(day["bun"])
    assert raw_close == (7 * KG, 3500)
    assert finished_close == (5 * KG, 500)
    assert bun_close == (16 * KG, 1600)
    margin = ok(m.get("/api/v1/inventory/margin", params={"business_date": "2026-03-10"}))
    assert margin["net_revenue_cents"] == 8851
    assert margin["cogs_cents"] == 1300  # 500 recipe + 400 buns + 400 finished
    closing_value = sum(row[1] for row in (raw_close, finished_close, bun_close))
    assert closing_value + margin["cogs_cents"] + posted["summary"]["loss_cents"] == 7000

    daily = ok(m.get("/api/v1/reports/daily", params={"business_date": "2026-03-10"}))
    expected = {"sale_count": 4, "total_cents": 13456, "refund_total_cents": 2480,
                "net_total_cents": 10976, "net_vat_cents": 2125}
    assert {k: daily[k] for k in expected} == expected

    # Compare independently calculated report totals to the export, while
    # keeping CSV generation distinct from external accounting acknowledgement.
    response = m.get("/api/v1/admin/sales", params={
        "date_from": "2026-03-10", "date_to": "2026-03-10", "format": "csv",
    })
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(response.text.lstrip("\ufeff")), delimiter=";"))

    def cents(value):
        return int(Decimal(value.replace(",", ".")) * 100)

    assert sum(r["Dokument"] == "Arve" for r in rows) == 4
    assert sum(cents(r["Kokku €"]) for r in rows if r["Dokument"] == "Arve") == 13456
    assert sum(cents(r["Kokku €"]) for r in rows if r["Dokument"] == "Kreeditarve") == -2480
    assert sum(cents(r["Kokku €"]) for r in rows) == 10976
    assert sum(cents(r["Käibemaks €"]) for r in rows) == 2125

    for register, drawer, counted in (("R1", day["d1"], 11700), ("R2", day["d2"], 4275)):
        assert a.drawer(register)["expected_cents"] == counted
        assert ok(a.post(f"/api/v1/drawer/{drawer['id']}/close", {"counted_cents": counted}))["variance_cents"] == 0

    # Consume the closing events before expecting the async pipeline to be clear.
    run_worker(inv)
    run_worker(inv)
    report = recon(m)
    checks = by_check(report)
    assert report["ok"] and not report["complete"], report
    assert {k for k, c in checks.items() if c["status"] != "ok"} == {"R8.books_export"}, checks
    assert checks["R8.books_export"]["pending"][0]["export_rows_not_acknowledged"] == 6
