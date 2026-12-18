"""AXAR sale-side lineage: adjacent direct item must not inherit a recipe component.

Run on the application checkout: copy to products/axar-pos/tests; run pytest.
Synthetic, no real payments. The 100-ingredient case is a regression test,
not xfailed: it must fail on an affected SHA.
"""
import pytest
from sqlalchemy import select

from axar_pos.models import SaleConsumptionPlan, StockMovement
from test_inventory import GROSS_10_NET, KG, deliver, inv, run_worker, stock_of  # noqa: F401


@pytest.mark.parametrize("recipe_size", [99, 100])
def test_restock_keeps_original_sale_item_and_cost_at_recipe_boundary(a, inv, recipe_size):
    m = inv["m"]

    def item(sku, kind, uom):
        result = m.post("/api/v1/inventory/items", {"sku": sku, "name": sku, "kind": kind, "uom": uom})
        assert result.status_code == 201, result.text
        return result.json()["id"]

    potato = inv["potato"]
    sealed = item("SEALED", "finished", "pcs")
    fillers = [item(f"COMP-{i:03}", "ingredient", "kg") for i in range(recipe_size - 1)]
    deliver(inv, doc_no="BOUNDARY", qty=2 * KG, net=400, vat=0, extra_lines=[
        {"item_id": i, "qty_micro": 2 * KG, "net_cents": 1400 if i == sealed else 2, "vat_rate_bp": 0}
        for i in [sealed, *fillers]
    ])
    created = m.post("/api/v1/inventory/recipes", {
        "product_id": inv["supp"], "valid_from": "2026-01-01",
        "lines": [{"item_id": i, "qty_micro": KG} for i in [*fillers, potato]],
    })
    assert created.status_code == 201, created.text
    bound = m.post("/api/v1/inventory/sell-item", {"product_id": inv["supp2"], "item_id": sealed})
    assert bound.status_code == 200, bound.text
    a.open_drawer()
    sold = a.sell([("SUPP", 1), ("SUPP2", 1)], 2 * GROSS_10_NET)
    assert sold.status_code == 201, sold.text
    sid = sold.json()["id"]
    run_worker(inv)
    assert stock_of(inv, potato)["qty_micro"] == stock_of(inv, sealed)["qty_micro"] == KG

    response = m.post(f"/api/v1/sales/{sid}/refunds", {
        "register_id": a.register_id(), "reason": "unopened product returned",
        "lines": [{"line_no": 2, "quantity": 1, "disposition": "restock"}],
    }, headers={"Idempotency-Key": "prime-boundary-refund"})
    assert response.status_code == 201, response.text
    run_worker(inv)
    run_worker(inv)

    with inv["app"].state.session_factory() as s:
        plan = dict(s.execute(select(SaleConsumptionPlan.item_id, SaleConsumptionPlan.ref_line)
                              .where(SaleConsumptionPlan.sale_id == sid)).all())
        back = s.execute(select(StockMovement.item_id, StockMovement.qty_micro, StockMovement.value_cents,
                                StockMovement.cogs_cents).where(StockMovement.kind == "refund_restock",
                                StockMovement.ref_id == response.json()["id"])).all()
    got = [(x["qty_micro"], x["value_cents"]) for x in [stock_of(inv, potato), stock_of(inv, sealed)]]
    assert (got, back) == ([(KG, 200), (2 * KG, 1400)], [(sealed, KG, 700, -700)]), (
        f"Recipe ingredient ref={plan[potato]}, sealed item ref={plan[sealed]}; actual: {got}, {back}"
    )
    assert plan[potato] != plan[sealed], "Adjacent sale lines must not share a movement identity"
