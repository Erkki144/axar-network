"""Offline stock disposition must survive the wire and retain sale-time source."""
import json

from axar_pos import services, worker
from test_offline_authority import till, shop, world, settings, ready, inbox, forge  # noqa: F401
from test_offline_device_binding import _documents
from test_inventory import deliver, stock_of, KG
from test_purchase_cost_evidence import evidence
from conftest import Api


def setup_stock(client, loc, product_id):
    def created(path, body):
        response = client.post(path, body)
        assert response.status_code == 201, response.text
        return response.json()["id"]

    wh = created("/api/v1/inventory/warehouses",
                 {"location_id": loc, "code": "W1", "name": "Kohviku ladu", "is_default": True})
    item = created("/api/v1/inventory/items",
                   {"sku": "PACK", "name": "Kohvipakk", "kind": "resale", "uom": "pcs"})
    supplier = created("/api/v1/inventory/suppliers", {"code": "SUP", "name": "Tarnija"})
    r = client.post("/api/v1/inventory/sell-item", {"product_id": product_id, "item_id": item})
    assert r.status_code == 200, r.text
    inv = {"m": client, "wh": wh, "potato": item, "sup": supplier}
    note = deliver(inv, qty=10 * KG, net=1000)
    return inv, note


def central_stock(shop):
    pid = next(p["id"] for p in shop["till"].get("/api/v1/products").json() if p["sku"] == "KOHV")
    inv, note = setup_stock(shop["adm"], shop["loc"], pid)
    return inv, note, pid


def edge_refund(till, shop, sale_id, key, disposition, reason=None):
    with till.f() as s:
        return services.create_cash_refund(
            s, tenant_id="t-a", register_id=1, cashier_id=shop["cashier"], role="manager",
            sale_id=sale_id, idempotency_key=key,
            lines=[services.RefundLineRequest(1, 1, disposition, reason)], reason="klient tagastas",
            settings=till.settings, now=till.clock(), approved_by=shop["manager"])[0].id


def test_offline_restock_and_waste_follow_original_sale_and_late_invoice(till, shop, settings):
    centre = shop["w"].app
    inv, note, pid = central_stock(shop)
    edge = Api(till.http, "t-a").as_role("manager")
    edge_inv, _ = setup_stock(edge, 1, edge.product_id("KOHV"))
    cashier = ready(till)
    till.up = False
    sale = cashier.sell([("KOHV", 3)], 1000, register="L1R1")
    assert sale.status_code == 201, sale.text
    worker.run_once(till.app.state.request_factory, till.settings, "edge-stock")
    assert stock_of(edge_inv, edge_inv["potato"])["qty_micro"] == 7 * KG

    till.up = True
    till.contact()
    worker.run_once(centre.state.request_factory, settings, "centre-stock")
    assert stock_of(inv, inv["potato"])["qty_micro"] == 7 * KG
    inv["m"] = shop["w"].admin()
    invoice = deliver(inv, doc_no="INV", qty=10 * KG, net=2000, doc_type="invoice", matches=note)
    assert stock_of(inv, inv["potato"])["value_cents"] == 1400

    # Later catalog change: the same sale offer now uses a recipe.
    # An earlier sealed good remains a sealed good and returns to its original item.
    card = inv["m"].get(f"/api/v1/catalog/products/{pid}").json()
    changed = inv["m"].put(f"/api/v1/catalog/products/{pid}",
                           {"version":card["version"], "stock_mode":"none"})
    assert changed.status_code == 200, changed.text
    ingredient = inv["m"].post("/api/v1/inventory/items",
                              {"sku":"ING", "name":"Uus tooraine", "kind":"ingredient", "uom":"kg"})
    assert ingredient.status_code == 201, ingredient.text
    recipe = inv["m"].post("/api/v1/inventory/recipes", {
        "product_id": pid, "valid_from": "2026-03-10",
        "lines": [{"item_id": ingredient.json()["id"], "qty_micro": KG}]})
    assert recipe.status_code == 201, recipe.text

    till.up = False
    edge_refund(till, shop, sale.json()["id"], "restock-1", "restock")
    edge_refund(till, shop, sale.json()["id"], "waste-1", "waste", "katki läinud")
    worker.run_once(till.app.state.request_factory, till.settings, "edge-stock")
    assert stock_of(edge_inv, edge_inv["potato"])["qty_micro"] == 8 * KG
    assert till.agent.run_once().state == "retry"
    till.up = True
    till.contact()
    till.contact()
    worker.run_once(centre.state.request_factory, settings, "centre-stock")
    worker.run_once(centre.state.request_factory, settings, "centre-stock")
    assert [r.status for r in inbox(shop)] == ["accepted", "accepted", "accepted"]
    assert [len(x) for x in _documents(shop["w"])] == [1, 2]

    inv["m"] = shop["w"].admin()
    # Read linked central refund lines through actual persisted records.
    from sqlalchemy import select
    from axar_pos.db import bind_tenant
    from axar_pos.models import RefundLine
    with centre.state.request_factory() as s:
        bind_tenant(s, "t-a")
        lines = list(s.scalars(select(RefundLine).where(RefundLine.tenant_id == "t-a").order_by(RefundLine.id)))
    assert [(x.disposition, x.waste_reason) for x in lines] == [("restock", None), ("waste", "katki läinud")]
    st = stock_of(inv, inv["potato"])
    assert (st["qty_micro"], st["value_cents"]) == (8 * KG, 1600)
    q = inv["m"].get("/api/v1/inventory/reconciliation").json()
    assert q["ok"] and q["cogs_cents"] == 400
    assert evidence(inv, invoice)["status"] == "balanced"
    report = inv["m"].get("/api/v1/admin/reconciliation").json()
    checks = {x["check"]:x["status"] for x in report["checks"]}
    assert checks["R9.stock_consumption"] == checks["R10.stock_ledger"] == checks["R13.offline_sync"] == "ok"


def test_legacy_offline_refund_of_stocked_sale_needs_explicit_disposition(forge, shop, settings):
    inv, _, _ = central_stock(shop)
    assert forge()[0] == "accepted"
    app = shop["w"].app
    worker.run_once(app.state.request_factory, settings, "centre-stock")
    original = forge.state["id"]
    base = {"register_code":"L1R1", "cashier_id":shop["cashier"], "approved_by":shop["manager"],
            "role":"manager", "reason":"legacy test", "original_entry_id":original,
            "sale_lines":[[1,1]], "expect":{"total_cents":250, "cash_paid_cents":250}}
    status, why = forge(kind="refund", base=base)
    assert status == "quarantined" and "disposition" in why
    assert [len(x) for x in _documents(shop["w"])] == [1, 0]
    [_, pending] = inbox(shop)
    retry = shop["adm"].post(f"/api/v1/sync/quarantine/{pending.id}/retry")
    assert retry.status_code == 409 and "disposition" in retry.text
    assert stock_of(inv, inv["potato"])["qty_micro"] == 9 * KG


def test_invalid_dispositions_are_quarantined_then_explicit_restock_can_proceed(forge, shop, settings):
    inv, _, _ = central_stock(shop)
    assert forge()[0] == "accepted"
    app = shop["w"].app
    worker.run_once(app.state.request_factory, settings, "centre-stock")
    base = {"register_code":"L1R1", "cashier_id":shop["cashier"], "approved_by":shop["manager"],
            "role":"manager", "reason":"return test", "original_entry_id":forge.state["id"],
            "expect":{"total_cents":250, "cash_paid_cents":250}}
    for invalid in ([1,1,"unknown",None], [1,1,"waste",None], [1,1,"restock",9]):
        status, _ = forge({"sale_lines":[invalid]}, kind="refund", base=base)
        assert status == "quarantined"
    assert [len(x) for x in _documents(shop["w"])] == [1,0]
    assert forge({"sale_lines":[[1,1,"restock",None]]}, kind="refund", base=base)[0] == "accepted"
    worker.run_once(app.state.request_factory, settings, "centre-stock")
    assert [len(x) for x in _documents(shop["w"])] == [1,1]
    st = stock_of(inv, inv["potato"])
    assert (st["qty_micro"], st["value_cents"]) == (10 * KG, 1000)
