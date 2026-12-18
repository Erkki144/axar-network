"""AION 17.12 (#60): R10 compares both sides - a lost balance row was invisible before."""

from __future__ import annotations

from test_e2e_chain_reconciliation import by_check, day, recon, tamper  # noqa: F401  (fixture)

R10 = "R10.stock_ledger"


def _bun(day):  # noqa: F811
    return next(x for x in day["m"].get("/api/v1/inventory/stock").json() if x["item_id"] == day["bun"])


def test_a_lost_balance_row_is_named_with_its_movements(day, b):  # noqa: F811
    row = _bun(day)
    tamper(day["inv"]["app"], "DELETE FROM stock_balances WHERE item_id = :i", i=day["bun"])
    assert by_check(recon(day["m"]))[R10]["problems"] == [
        {"item_id": day["bun"], "warehouse_id": row["warehouse_id"], "balance": None,
         "movements": [row["qty_micro"], row["value_cents"]]}]
    assert by_check(recon(b.as_role("manager")))[R10]["status"] == "ok"        # another company hears nothing


def test_a_lost_balance_row_is_named_even_when_movements_sum_to_zero(day):  # noqa: F811
    row = _bun(day)
    app = day["inv"]["app"]
    tamper(app, "INSERT INTO stock_movements (tenant_id, item_id, warehouse_id, kind, qty_micro, value_cents, cogs_cents, "
                "ref_type, ref_id, ref_line, negative_stock, business_date, created_at) VALUES ('t-a', :i, :w, 'transfer_out', "
                ":q, :v, 0, 'test', 'zero', 1, false, '2026-03-10', CURRENT_TIMESTAMP)",
           i=day["bun"], w=row["warehouse_id"], q=-row["qty_micro"], v=-row["value_cents"])
    tamper(app, "DELETE FROM stock_balances WHERE item_id = :i", i=day["bun"])
    assert by_check(recon(day["m"]))[R10]["problems"][0]["movements"] == [0, 0]


def test_a_balance_without_movements_is_named_but_an_untouched_zero_is_fine(day):  # noqa: F811
    app, m = day["inv"]["app"], day["m"]
    new = m.post("/api/v1/inventory/items", {"sku": "NEW", "name": "Uus", "kind": "ingredient", "uom": "kg"}).json()["id"]
    w = _bun(day)["warehouse_id"]
    tamper(app, "INSERT INTO stock_balances (item_id, warehouse_id, tenant_id, qty_micro, value_cents, "
                "last_unit_cost_micro) VALUES (:i, :w, 't-a', 0, 0, 0)", i=new, w=w)
    assert by_check(recon(m))[R10]["status"] == "ok"
    tamper(app, "UPDATE stock_balances SET qty_micro = 5 WHERE item_id = :i", i=new)
    assert by_check(recon(m))[R10]["problems"] == [
        {"item_id": new, "warehouse_id": w, "balance": [5, 0], "movements": [0, 0]}]


def test_the_trace_of_a_counter_sale_shows_its_kitchen_ticket(a):
    a.open_drawer(5000)
    a.sell([("KOHV", 1)], 1000)                                              # another counter sale: not in the trace
    sale = a.sell([("KOHV", 2)], 1000).json()
    t = a.as_role("manager").get(f"/api/v1/admin/trace/sales/{sale['id']}").json()
    assert [[ln["quantity"] for ln in k["lines"]] for k in t["kitchen_tickets"]] == [[2]]
    assert "kitchen.ticket.created" in {e["type"] for e in t["events"]}
