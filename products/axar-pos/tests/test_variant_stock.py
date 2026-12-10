"""#60 (AION 10.12): variant-specific ingredient consumption.

"Latte" has variants "tavaline piim" and "kaerapiim" (owner 08.12). A variant without a
recipe of its own consumes its base's recipe; a variant with its own recipe consumes only
that one. Before this, a new variant sold without consuming anything (stock_mode "none"),
so stock and COGS were silently wrong and reconciliation R9 did not notice.

Expected values, worked out by hand (net prices, 24 % VAT on the receipt is not stock cost):
  beans €20.00/kg, milk €1.00/l, oat drink €2.50/l
  base "Kohv" / variant V1 (no own recipe): 18 g beans + 200 ml milk = 36 + 20 = 56 c
  variant V2 kaerapiim (own recipe):         18 g beans + 200 ml oat  = 36 + 50 = 86 c
  sold 3 × V1 + 2 × V2  →  beans 90 g, milk 600 ml, oat 400 ml; COGS 3·56 + 2·86 = 340 c
Runs on SQLite and PostgreSQL (AXAR_TEST_PG)."""

import uuid

from test_inventory import KG, inv, run_worker  # noqa: F401  (inv is a fixture)
from test_catalog_pricing import till
from test_product_variants import make_oat_latte

G = KG // 1000          # micro units per gram / per millilitre


def _setup(a, inv):
    m = inv["m"]
    items = {}
    for sku, name, uom in (("BEANS", "Kohvioad", "kg"), ("MILK", "Piim", "l"), ("OAT", "Kaerajook", "l")):
        r = m.post("/api/v1/inventory/items", {"sku": sku, "name": name, "kind": "ingredient", "uom": uom})
        assert r.status_code == 201, r.text
        items[sku] = r.json()["id"]
    doc = m.post("/api/v1/inventory/documents", {
        "supplier_id": inv["sup"], "doc_type": "delivery_note", "doc_no": "SL-KOHV", "doc_date": "2026-03-10",
        "warehouse_id": inv["wh"], "freight_cents": 0, "matches_document_id": None,
        "lines": [{"item_id": items["BEANS"], "qty_micro": 1 * KG, "net_cents": 2000, "vat_rate_bp": 2400},
                  {"item_id": items["MILK"], "qty_micro": 10 * KG, "net_cents": 1000, "vat_rate_bp": 2400},
                  {"item_id": items["OAT"], "qty_micro": 4 * KG, "net_cents": 1000, "vat_rate_bp": 2400}]})
    assert doc.status_code == 201, doc.text
    assert m.post(f"/api/v1/inventory/documents/{doc.json()['id']}/post").status_code == 200
    # Variants first, recipes afterwards: the order an owner often works in.
    tav, kaer = make_oat_latte(a)
    for product_id, lines in ((a.product_id("KOHV"), [("BEANS", 18 * G), ("MILK", 200 * G)]),
                              (kaer["id"], [("BEANS", 18 * G), ("OAT", 200 * G)])):
        r = m.post("/api/v1/inventory/recipes", {"product_id": product_id, "valid_from": "2026-01-01",
                                                 "lines": [{"item_id": items[i], "qty_micro": q} for i, q in lines]})
        assert r.status_code == 201, r.text
    return items, tav, kaer


def _stock(inv):
    return {x["item_id"]: (x["qty_micro"], x["value_cents"]) for x in inv["m"].get("/api/v1/inventory/stock").json()}


def test_each_variant_consumes_its_own_recipe_or_its_bases(a, inv):
    items, tav, kaer = _setup(a, inv)
    a.open_drawer()
    sale = a.sell([(tav["sku"], 3), (kaer["sku"], 2)], 2000)
    assert sale.status_code == 201, sale.text
    run_worker(inv)
    st = _stock(inv)
    assert st[items["BEANS"]] == (1 * KG - 90 * G, 2000 - 180)
    assert st[items["MILK"]] == (10 * KG - 600 * G, 1000 - 60)
    assert st[items["OAT"]] == (4 * KG - 400 * G, 1000 - 100)
    margin = inv["m"].get("/api/v1/inventory/margin?business_date=2026-03-10").json()
    assert margin["cogs_cents"] == 340
    rep = inv["m"].get("/api/v1/inventory/reconciliation").json()
    assert rep["ok"] and rep["cogs_cents"] == 340, rep
    checks = {c["check"]: c for c in inv["m"].get("/api/v1/admin/reconciliation").json()["checks"]}
    assert checks["R9.stock_consumption"]["status"] == "ok", checks["R9.stock_consumption"]
    run_worker(inv)                                                     # redelivery consumes nothing more
    assert _stock(inv) == st


def test_a_variant_that_follows_its_bases_recipe_is_prepared_food_on_a_refund(a, inv):
    items, tav, _kaer = _setup(a, inv)
    a.open_drawer()
    sale = a.sell([(tav["sku"], 1)], 1000).json()
    run_worker(inv)
    assert till(a)[tav["sku"]]["stock_mode"] == "recipe"                          # the refund dialog offers waste, not restock
    body = {"register_id": a.register_id(), "reason": "klient tagastas",
            "lines": [{"line_no": 1, "quantity": 1, "disposition": "restock"}]}
    m = a.as_role("manager")
    r = m.post(f"/api/v1/sales/{sale['id']}/refunds", body, headers={"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 422 and "prepared food" in r.text           # never back into stock as ingredients
    body["lines"][0].update(disposition="waste", waste_reason="maha kukkunud")
    r = m.post(f"/api/v1/sales/{sale['id']}/refunds", body, headers={"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text
    assert _stock(inv)[items["MILK"]][0] == 10 * KG - 200 * G         # waste: nothing comes back


def test_a_variant_of_an_unstocked_product_stays_unstocked(a, inv):
    """No recipe anywhere: nothing is consumed and reconciliation stays clean."""
    tav, _kaer = make_oat_latte(a)
    a.open_drawer()
    assert a.sell([(tav["sku"], 2)], 1000).status_code == 201
    run_worker(inv)
    assert all(q == 0 for q, _v in _stock(inv).values())
    checks = {c["check"]: c for c in inv["m"].get("/api/v1/admin/reconciliation").json()["checks"]}
    assert checks["R9.stock_consumption"]["status"] == "ok"
