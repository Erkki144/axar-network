"""One real signed offline stream across product costing and R10/R13.

No external terminal or accounting provider; the till and centre are separate
local databases. Every expected quantity/value below comes from a hand oracle.
"""
from test_offline_authority import till, shop, world, settings, ready, inbox  # noqa: F401
from test_offline_device_binding import _documents
from test_inventory import deliver, stock_of, KG
from test_purchase_cost_evidence import evidence, data
from axar_pos import worker


def test_signed_offline_cash_refund_late_invoice_and_authority_quarantine(till, shop, settings):
    centre = shop["w"].app
    admin = shop["adm"]

    def created(path, body):
        response = admin.post(path, body)
        assert response.status_code == 201, response.text
        return response.json()["id"]

    wh = created("/api/v1/inventory/warehouses",
                 {"location_id": shop["loc"], "code": "W1", "name": "Kohviku ladu", "is_default": True})
    item = created("/api/v1/inventory/items",
                   {"sku": "PACK", "name": "Kohvipakk", "kind": "resale", "uom": "pcs"})
    supplier = created("/api/v1/inventory/suppliers", {"code": "SUP", "name": "Tarnija"})
    pid = next(p["id"] for p in shop["till"].get("/api/v1/products").json() if p["sku"] == "KOHV")
    linked = admin.post("/api/v1/inventory/sell-item", {"product_id": pid, "item_id": item})
    assert linked.status_code == 200, linked.text
    inv = {"m": admin, "wh": wh, "potato": item, "sup": supplier}
    note = deliver(inv, qty=10 * KG, net=1000)

    cashier = ready(till)
    till.up = False
    sale = cashier.sell([("KOHV", 2)], 1000, register="L1R1")
    assert sale.status_code == 201, sale.text
    till.refund(sale.json()["id"], shop["cashier"], shop["manager"])
    assert till.agent.run_once().state == "retry"
    till.up = True
    till.contact()
    assert [row.status for row in inbox(shop)] == ["accepted", "accepted"]
    worker.run_once(centre.state.request_factory, settings, "core-offline")
    till.contact()
    worker.run_once(centre.state.request_factory, settings, "core-offline")
    [central_sale], [refund] = _documents(shop["w"])
    assert (central_sale.total_cents, refund.total_cents) == (500, 250)
    # The refund returned money only; do not infer that a product came back.
    admin = shop["w"].admin()
    inv["m"] = admin
    assert (stock_of(inv, item)["qty_micro"], stock_of(inv, item)["value_cents"]) == (8 * KG, 800)
    invoice = deliver(inv, doc_no="INV", qty=10 * KG, net=2000, doc_type="invoice", matches=note)
    p = evidence(inv, invoice)
    assert (p["status"], p["stock_cents"], p["cogs_cents"], p["open_cents"]) == ("balanced", 800, 200, 0)
    assert (stock_of(inv, item)["qty_micro"], stock_of(inv, item)["value_cents"]) == (8 * KG, 1600)
    assert admin.post("/api/v1/inventory/documents", data(inv, note, "INV-DUP")).status_code == 409
    report = admin.get("/api/v1/admin/reconciliation").json()
    checks = {x["check"]: x["status"] for x in report["checks"]}
    assert checks["R10.stock_ledger"] == checks["R13.offline_sync"] == "ok"

    # A later sale physically taken on the disconnected till after authority
    # withdrawal may not become a central sale or silently consume stock.
    till.up = False
    assert admin.post(f"/api/v1/admin/staff/{shop['cashier']}/deactivate").status_code == 200
    assert cashier.sell([("KOHV", 1)], 1000, register="L1R1").status_code == 201
    till.session = shop["w"].till(shop["dev"], shop["manager"], "7351")
    till.up = True
    till.contact()
    till.contact()
    worker.run_once(centre.state.request_factory, settings, "core-offline")
    rows = inbox(shop)
    assert [row.status for row in rows] == ["accepted", "accepted", "quarantined"]
    assert rows[-1].sale_id is None and rows[-1].reason.startswith("authority:")
    assert [len(x) for x in _documents(shop["w"])] == [1, 1]
    admin = shop["w"].admin()
    inv["m"] = admin
    assert (stock_of(inv, item)["qty_micro"], stock_of(inv, item)["value_cents"]) == (8 * KG, 1600)
    report = admin.get("/api/v1/admin/reconciliation").json()
    checks = {x["check"]: x["status"] for x in report["checks"]}
    assert checks["R10.stock_ledger"] == "ok" and checks["R13.offline_sync"] == "warning"
    assert not report["complete"]
    # Physical cash disposition is deliberately unresolved, not asserted paid or lost.
