"""PRIME focus-gate: physical subassembly + finished item + made-to-order sale.

On pinned AXAR cabb04d, place this under products/axar-pos/tests and run pytest.
Purchase quantities are already normalized; no pack support, O2, PG, browser,
external journal or actual yield variance is asserted by this SQLite run.
"""
import json

from sqlalchemy import select
from axar_pos.models import ExportQueue
from test_inventory import KG, GROSS_10_NET, deliver, inv, recipe, recon, run_worker, stock_of  # noqa: F401


def test_prime_focus_subassembly_and_sell_both_paths(a, inv):
    m = inv["m"]
    wh, raw = inv["wh"], inv["potato"]

    def add_item(sku, unit):
        r = m.post("/api/v1/inventory/items", {"sku": sku, "name": sku, "kind": "finished", "uom": unit})
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def batch(output, component, used, made, suffix, expected_cost):
        recipe_response = m.post("/api/v1/inventory/recipes", {
            "output_item_id": output, "valid_from": "2026-01-01",
            "yield_micro": made, "lines": [{"item_id": component, "qty_micro": used}]
        })
        assert recipe_response.status_code == 201, recipe_response.text
        body = {"output_item_id": output, "warehouse_id": wh, "batches": 1}
        headers = {"Idempotency-Key": "prime-focus-batch-" + suffix}
        first = m.post("/api/v1/inventory/production", body, headers=headers)
        retry = m.post("/api/v1/inventory/production", body, headers=headers)
        assert first.status_code == 201 and retry.status_code in (200, 201), (first.text, retry.text)
        assert first.json() == retry.json() and first.json()["cost_cents"] == expected_cost

    def stock(item):
        row = stock_of(inv, item)
        assert row["warehouse_id"] == wh
        return row["qty_micro"], row["value_cents"]

    # Two synthetic 2.5 kg packs = 5 kg, passed in the API's canonical units.
    doc = deliver(inv, doc_no="FOCUS-1", qty=5 * KG, net=2500, vat=0)
    assert stock(raw) == (5 * KG, 2500)
    repeated = m.post(f"/api/v1/inventory/documents/{doc}/post")
    assert repeated.status_code == 409, repeated.text
    semi = add_item("PREP", "kg")
    finished = add_item("FIN", "pcs")
    batch(semi, raw, 2 * KG, 1_600_000, "semi", 1000)
    batch(finished, semi, 800_000, 4 * KG, "finished", 500)
    assert [stock(i) for i in [raw, semi, finished]] == [(3 * KG, 1500), (800_000, 500), (4 * KG, 500)]
    assert recon(inv)["cogs_cents"] == 0                       # production is not a sale
    assert m.post("/api/v1/inventory/sell-item", {"product_id": inv["supp2"], "item_id": finished}).status_code == 200
    recipe(inv, per_portion=200_000, product="supp")
    a.open_drawer()
    event = a.sell([("SUPP2", 2), ("SUPP", 1)], 3 * GROSS_10_NET)
    assert event.status_code == 201 and event.json()["net_cents"] == 3000, event.text
    sale_id = event.json()["id"]
    for _ in range(3):
        run_worker(inv)
    assert [stock(i) for i in [raw, semi, finished]] == [(2_800_000, 1400), (800_000, 500), (2 * KG, 250)]
    result = recon(inv)
    assert (result["stock_value_cents"], result["cogs_cents"]) == (2150, 350)
    assert result["stock_value_cents"] + result["cogs_cents"] == 2500
    margin = m.get("/api/v1/inventory/margin?business_date=2026-03-10").json()
    assert (margin["net_revenue_cents"], margin["cogs_cents"], margin["gross_margin_cents"]) == (3000, 350, 2650)

    # Export pending is not an external posting or ACK. On this SHA the sale
    # export conveys totals, but no actual production/COGS posting in that row.
    with inv["app"].state.session_factory() as s:
        rows = list(s.scalars(select(ExportQueue).where(ExportQueue.destination == "books")))
        selected = [(r, json.loads(r.payload)) for r in rows if r.event_type == "pos.sale.completed"]
        assert len(selected) == 1
        outbound, payload = selected[0]
        assert outbound.status == "pending" and payload["sale_id"] == sale_id
        assert payload["net_cents"] == 3000 and "cogs_cents" not in payload
