"""Independent synthetic F107 acceptance, separate from peer tests."""
from datetime import timedelta

from axar_pos import edge_catalog
from axar_pos.models import DeviceInbox, Product, Refund, Sale, SaleConsumptionPlan
from test_late_sale_stock_source import (
    KG, arrive, central, cost, deliver, goods, kati, link, make_till,
    ok, packs, r9, refund, sell, settings, shop, till, upgrade, world,
)  # noqa: F401 - fixtures
from test_till_refund_stock import mode, pid


def test_two_warehouse_generations_and_return_replayed(shop, till, kati, settings, goods):
    inv, a, _b = goods
    adm = shop["w"].admin()
    second = ok(adm.post("/api/v1/inventory/warehouses", {
        "location_id": shop["loc"], "code": "W2", "name": "Teine"}), 201)["id"]
    deliver({**inv, "m": adm, "wh": second}, doc_no="W2", qty=10 * KG, net=3000)
    shop["w"].clock.at += timedelta(minutes=3)
    old = sell(kati, till, "cash")["id"]
    shop["w"].clock.at += timedelta(minutes=3)
    ok(adm.put(f"/api/v1/inventory/warehouses/{second}", {"is_default": True}))
    shop["w"].clock.at += timedelta(minutes=3)
    sell(kati, till, "cash")
    shop["w"].clock.at += timedelta(minutes=3)
    refund(kati, till, old, "old-warehouse-return", "restock")
    arrive(shop, till, settings)
    arrive(shop, till, settings)
    inv["m"] = shop["w"].admin()
    actual = {x["warehouse_id"]: (x["qty_micro"] // KG, x["value_cents"])
              for x in ok(inv["m"].get("/api/v1/inventory/stock")) if x["item_id"] == a}
    assert (actual, cost(inv)) == ({inv["wh"]: (9, 900), second: (8, 2400)}, 700)
    assert len(central(shop, Sale)) == 2
    assert len(central(shop, Refund)) == 1
    assert {p.warehouse_id for p in central(shop, SaleConsumptionPlan)} == {inv["wh"], second}
    assert r9(shop)["status"] == "ok"
    assert all(x.status == "accepted" for x in central(shop, DeviceInbox))


def test_pre_history_no_consumption_must_not_look_proven(shop, till, kati, settings, goods):
    # The legacy till's sale occurred before upgrade. At upgrade the current
    # product is no longer stock-tracked. We cannot infer that it never was.
    inv, a, _b = goods
    sell(kati, till, "cash")
    shop["w"].clock.at += timedelta(minutes=3)
    link(shop, None)
    upgrade(settings, shop)
    arrive(shop, till, settings)
    inv["m"] = shop["w"].admin()
    actual = {x["warehouse_id"]: (x["qty_micro"] // KG, x["value_cents"])
              for x in ok(inv["m"].get("/api/v1/inventory/stock")) if x["item_id"] == a}
    assert (actual, cost(inv)) == ({inv["wh"]: (10, 1000)}, 0)
    assert not central(shop, SaleConsumptionPlan)
    finding = r9(shop)
    assert (finding["status"], finding["pending_count"], finding["pending"][0]["lines"]) == ("warning", 1, [1])
    assert "not proven" in finding["pending"][0]["reason"]


def test_refreshed_catalog_updates_stock_mode_without_rewriting_old_sale(shop, till, kati, settings, goods):
    _inv, a, _b = goods
    old = sell(kati, till, "cash")["id"]
    till.up = True
    shop["w"].clock.at += timedelta(minutes=3)
    link(shop, None)
    ok(shop["w"].admin().post("/api/v1/inventory/recipes", {
        "product_id": pid(shop), "valid_from": "2026-03-10", "lines": [{"item_id": a, "qty_micro": KG}]}), 201)
    refresher = edge_catalog.Refresher(till.app.state.request_factory, till.settings)
    assert refresher.round() > 0
    assert next(p for p in till.rows(Product) if p.sku == "KOHV").stock_mode == "recipe"
    till.up = False
    shop["w"].clock.at += timedelta(minutes=3)
    new = sell(kati, till, "cash")["id"]
    assert mode(kati, old) == ["item"]
    assert mode(kati, new) == ["recipe"]
