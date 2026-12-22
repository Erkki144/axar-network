"""#60 / #81 (AION 05.12): golden path on current main with REAL identity.

No demo headers anywhere: owner and a second manager log into OFFICE with
password + TOTP; the cashier and the approving manager use only their PINs on
an enrolled till bound to one register. Runs on SQLite and on PostgreSQL with
the non-owner RLS role (AXAR_TEST_PG).

Path: owner -> staff + PINs + explicit till grants -> device enrolment ->
catalog product (price approved by a second person) -> warehouse, item,
supplier, delivery note posted -> recipe -> PIN login -> drawer -> two cash
sales -> refund approved by the manager's PIN alone -> event worker ->
stock / COGS / daily report / drawer close / reconciliation.

Every expected number is computed HERE from the inputs, independently of the
server's own calculations.

What does not exist yet is marked xfail(strict=True), so it shows up in every
run and turns red the day it starts to work (the marker must then go):
invoice credit notes (#48; per-line refund restock / write-off exists).
"""

from __future__ import annotations

import uuid

import pytest

from axar_pos import worker
from test_auth import MGR_PW, settings, world  # noqa: F401  (fixtures)

# ------------------------------------------------------------------ inputs
SOUP_PRICE = 650                 # € 6.50 incl. 24 % VAT, per portion
KG = 1_000_000                   # micro units per kg
DELIVERED_KG = 10
DELIVERY_NET = 5_000             # € 50.00 net for 10 kg -> € 5.00 / kg
PORTION_KG_MICRO = 250_000       # 0.25 kg potato per portion
FLOAT = 5_000
SALE_1_QTY, SALE_2_QTY, REFUND_QTY = 4, 2, 1
TENDER_1 = 3_000                 # for € 26.00

# ------------------------------------------------- independent expectations
SOLD = SALE_1_QTY + SALE_2_QTY
GROSS_SALES = SOLD * SOUP_PRICE                                    # 3 900
REFUNDED = REFUND_QTY * SOUP_PRICE                                  # 650
NET_OF_REFUNDS = GROSS_SALES - REFUNDED                            # 3 250
DRAWER_EXPECTED = FLOAT + GROSS_SALES - REFUNDED                   # 8 250 (all amounts are 5-cent multiples)
CONSUMED_MICRO = SOLD * PORTION_KG_MICRO                           # 1.5 kg; a refund does NOT restock (#48)
STOCK_LEFT_MICRO = DELIVERED_KG * KG - CONSUMED_MICRO              # 8.5 kg
COST_PER_KG = DELIVERY_NET // DELIVERED_KG                         # 500 cents
COGS = CONSUMED_MICRO * COST_PER_KG // KG                          # 750
STOCK_VALUE = DELIVERY_NET - COGS                                  # 4 250


def key():
    return str(uuid.uuid4())


@pytest.fixture
def path(world):
    w = world
    adm = w.admin()                                                             # owner, password + TOTP
    loc, reg = w.ids[("t-a", "L1")], w.ids[("t-a", "L1", "R1")]
    kati = w.staff(adm, "Kati", [("cashier", loc)], "4829")
    mart = w.staff(adm, "Mart", [("manager", None)], "7351")                 # tenant-wide: may approve prices
    for sid in (kati, mart):                                                    # #81: explicit grants, R1 only
        assert adm.put(f"/api/v1/admin/staff/{sid}/registers", {"register_ids": [reg]}).status_code == 200
    secret = adm.put(f"/api/v1/admin/staff/{mart}/credentials",
                     {"login": "mart", "password": MGR_PW}).json()["totp_secret"]
    mart_office = w.admin(login="mart", password=MGR_PW, secret=secret)
    dev = w.device(adm, loc="L1", reg="R1", name="Kassa 1")
    return {"w": w, "adm": adm, "mart_office": mart_office, "loc": loc, "reg": reg, "dev": dev,
            "kati": kati, "mart": mart}


def test_golden_path_from_office_setup_to_reconciliation(path):
    w, adm, reg = path["w"], path["adm"], path["reg"]

    # -- catalog: owner proposes, a second person approves the price (4 eyes)
    r = adm.post("/api/v1/catalog/products", {"sku": "SUPP", "name": "Kartulisupp",
                                              "base_price_cents": SOUP_PRICE, "stock_mode": "recipe"})
    assert r.status_code == 201, r.text
    product, draft = r.json()["product"], r.json()["price_draft"]
    assert adm.post(f"/api/v1/pricing/prices/{draft['id']}/approve", {}).status_code in (403, 409, 422)  # not own
    r = path["mart_office"].post(f"/api/v1/pricing/prices/{draft['id']}/approve", {})
    assert r.status_code == 200, r.text

    # -- inventory: warehouse, item, supplier, delivery note, recipe
    wh = adm.post("/api/v1/inventory/warehouses", {"location_id": path["loc"], "code": "W1", "name": "Ladu",
                                                   "is_default": True})
    item = adm.post("/api/v1/inventory/items", {"sku": "POTATO", "name": "Kartul", "kind": "ingredient", "uom": "kg"})
    sup = adm.post("/api/v1/inventory/suppliers", {"code": "FARM", "name": "Talu OÜ"})
    assert (wh.status_code, item.status_code, sup.status_code) == (201, 201, 201), (wh.text, item.text, sup.text)
    doc = adm.post("/api/v1/inventory/documents", {
        "supplier_id": sup.json()["id"], "doc_type": "delivery_note", "doc_no": "SL-1", "doc_date": "2026-03-10",
        "warehouse_id": wh.json()["id"], "freight_cents": 0, "matches_document_id": None,
        "lines": [{"item_id": item.json()["id"], "qty_micro": DELIVERED_KG * KG, "net_cents": DELIVERY_NET,
                   "vat_rate_bp": 2400}]})
    assert doc.status_code == 201, doc.text
    assert adm.post(f"/api/v1/inventory/documents/{doc.json()['id']}/post").status_code == 200
    r = adm.post("/api/v1/inventory/recipes", {"product_id": product["id"], "valid_from": "2026-01-01",
                                               "lines": [{"item_id": item.json()["id"],
                                                          "qty_micro": PORTION_KG_MICRO}]})
    assert r.status_code == 201, r.text

    # -- till: the PIN alone opens the device's register
    till = w.till(path["dev"], path["kati"], "4829")
    me = till.get("/api/v1/auth/me").json()
    assert (me["staff_id"], me["register_id"], me["kind"]) == (path["kati"], reg, "till")
    pid = next(p["id"] for p in till.get("/api/v1/products").json() if p["sku"] == "SUPP")
    assert till.post("/api/v1/drawer/open", {"register_id": reg, "opening_float_cents": FLOAT}).status_code == 201

    def sell(qty, tendered):
        r = till.post("/api/v1/sales/cash", {"register_id": reg, "tendered_cents": tendered,
                                             "lines": [{"product_id": pid, "quantity": qty}]},
                      {"Idempotency-Key": key()})
        assert r.status_code == 201, r.text
        return r.json()

    s1 = sell(SALE_1_QTY, TENDER_1)
    assert (s1["total_cents"], s1["change_cents"]) == (SALE_1_QTY * SOUP_PRICE, TENDER_1 - SALE_1_QTY * SOUP_PRICE)
    s2 = sell(SALE_2_QTY, SALE_2_QTY * SOUP_PRICE)

    # -- refund: the manager types only their PIN (#81 step-up); the cashier sends it
    body = {"register_id": reg, "lines": [{"line_no": 1, "quantity": REFUND_QTY}], "reason": "klient tagastas"}
    appr = till.post("/api/v1/auth/approvals", {"action": "refund", "pin": "7351",
                                                "request": {"sale_id": s1["id"], **body}})
    assert appr.status_code == 201, appr.text
    rf = till.post(f"/api/v1/sales/{s1['id']}/refunds", body,
                   {"Idempotency-Key": key(), "X-Approval-Id": appr.json()["approval_id"]})
    assert rf.status_code == 201, rf.text
    assert (rf.json()["total_cents"], rf.json()["approved_by"]) == (REFUNDED, path["mart"])

    # -- events: stock consumption and the accounting queue
    worker.run_once(w.app.state.request_factory, w.app.state.settings, "golden-path")

    stock = {x["sku"]: x for x in adm.get("/api/v1/inventory/stock").json()}
    assert (stock["POTATO"]["qty_micro"], stock["POTATO"]["value_cents"]) == (STOCK_LEFT_MICRO, STOCK_VALUE)
    margin = adm.get("/api/v1/inventory/margin?business_date=2026-03-10").json()
    assert margin["cogs_cents"] == COGS

    rpt = adm.get("/api/v1/reports/daily?business_date=2026-03-10").json()
    assert (rpt["sale_count"], rpt["total_cents"], rpt["net_total_cents"]) == (2, GROSS_SALES, NET_OF_REFUNDS)
    assert rpt["net_vat_cents"] + (rpt["net_total_cents"] - rpt["net_vat_cents"]) == NET_OF_REFUNDS
    assert {s1["id"], s2["id"]} <= {x["id"] for x in till.get("/api/v1/sales").json()}

    drawer = till.get(f"/api/v1/registers/{reg}/drawer").json()["drawer"]
    assert drawer["expected_cents"] == DRAWER_EXPECTED
    r = till.post(f"/api/v1/drawer/{drawer['id']}/close", {"counted_cents": DRAWER_EXPECTED})
    assert r.status_code == 200 and r.json()["variance_cents"] == 0, r.text

    worker.run_once(w.app.state.request_factory, w.app.state.settings, "golden-path")   # drawer.closed etc.
    rec = adm.get("/api/v1/admin/reconciliation").json()
    bad = {c["check"]: c for c in rec["checks"] if c["status"] != "ok"}
    assert rec["ok"] is True, rec
    # The only open item: accounting rows wait for a delivery adapter (none in main).
    assert set(bad) <= {"R8.books_export"}, bad


# ------------------------------------------------------------ known gaps


def test_office_creates_a_location_and_a_register(path):
    """#27 first slice (was xfail): OFFICE adds a place and its till; full checks in test_office_places.py."""
    r = path["adm"].post("/api/v1/admin/registers", {"location_id": path["loc"], "code": "R9", "name": "Kassa 9"})
    assert r.status_code == 201, r.text
    loc = path["adm"].post("/api/v1/admin/locations", {"code": "L9", "name": "Koht 9"})
    assert loc.status_code == 201, loc.text


def test_stock_transfer_between_warehouses(path):
    """#14 (was xfail): the endpoint exists and refuses an empty transfer; full checks in test_stock_transfers.py."""
    r = path["adm"].post("/api/v1/inventory/transfers", {"from_warehouse_id": 1, "to_warehouse_id": 2, "lines": []},
                         {"Idempotency-Key": key()})
    assert r.status_code == 422, r.text


@pytest.mark.xfail(strict=True, reason="#48 remaining: credit notes / invoice correction (restock & write-off exist)")
def test_invoice_credit_note_exists(path):
    r = path["adm"].get("/api/v1/credit-notes")
    assert r.status_code == 200
