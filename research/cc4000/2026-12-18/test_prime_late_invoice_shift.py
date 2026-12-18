"""Shift acceptance: a late price difference must not make an unsold item look sold.
No external accounting, entirely synthetic and isolated. The expected no-sale result
does not prescribe whether to revalue by lineage or book a separate price variance.
"""
import pytest

from test_inventory import KG, deliver, inv, recon  # noqa: F401


@pytest.mark.parametrize("moved_and_produced", [False, True])
def test_unsold_delivery_never_turns_late_price_difference_into_cogs(inv, moved_and_produced):
    manager, origin, item = inv["m"], inv["wh"], inv["potato"]
    note = deliver(inv, doc_no="LATE-SHIFT-SL", qty=10 * KG, net=1000, vat=0)
    if moved_and_produced:
        kiosk = manager.post("/api/v1/admin/locations", {"code": "LATE-K", "name": "Teine kiosk"})
        assert kiosk.status_code == 201, kiosk.text
        other = manager.post("/api/v1/inventory/warehouses",
                             {"location_id": kiosk.json()["id"], "code": "K-WH", "name": "Kioski ladu",
                              "is_default": True})
        assert other.status_code == 201, other.text
        t = manager.post("/api/v1/inventory/transfers", {
            "from_warehouse_id": origin, "to_warehouse_id": other.json()["id"],
            "lines": [{"item_id": item, "qty_micro": 4 * KG}]
        }, {"Idempotency-Key": "prime-late-shift-stock-transfer"})
        assert t.status_code == 201, t.text
        semi = manager.post("/api/v1/inventory/items",
                            {"sku": "LATE-PREP", "name": "Eeltöö", "kind": "finished", "uom": "kg"})
        assert semi.status_code == 201, semi.text
        out = semi.json()["id"]
        rec = manager.post("/api/v1/inventory/recipes", {
            "output_item_id": out, "valid_from": "2026-01-01", "yield_micro": 2 * KG,
            "lines": [{"item_id": item, "qty_micro": 3 * KG}]
        })
        assert rec.status_code == 201, rec.text
        prod = manager.post("/api/v1/inventory/production",
                            {"output_item_id": out, "warehouse_id": origin, "batches": 1},
                            {"Idempotency-Key": "prime-late-shift-prep"})
        assert prod.status_code == 201 and prod.json()["cost_cents"] == 300, prod.text

    def stock_quantities():
        return {(r["item_id"], r["warehouse_id"]): r["qty_micro"]
                for r in manager.get("/api/v1/inventory/stock").json()}

    assert (recon(inv)["stock_value_cents"], recon(inv)["cogs_cents"]) == (1000, 0)
    quantities = stock_quantities()
    deliver(inv, doc_no="LATE-SHIFT-ARVE", qty=10 * KG, net=2000, vat=0,
            doc_type="invoice", matches=note)
    assert stock_quantities() == quantities
    after = recon(inv)
    actual = (after["stock_value_cents"], after["cogs_cents"])
    assert actual[1] == 0, f"no sale took place: (stock_value_cents, cogs_cents)={actual}"
    if not moved_and_produced:
        assert actual[0] == 2000
