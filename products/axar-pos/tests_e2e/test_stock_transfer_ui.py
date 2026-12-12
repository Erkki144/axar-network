"""#14: goods move between two warehouses in the office browser.

10 pcs at € 1.00 net arrive in the café's warehouse; the office moves 4 pcs to the new harbour
place's warehouse: the stock screen shows both warehouses (6 + 4 pcs, € 6.00 + € 4.00), the move is
listed, and moving more than is left is refused with a visible reason and changes nothing.
"""

from __future__ import annotations

import httpx
from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from conftest import HEADERS

MGR = {**HEADERS, "X-Role": "manager"}


def call(srv, method, path, body=None):
    r = httpx.request(method, f"{srv.base}{path}", json=body, headers=MGR, timeout=5)
    assert r.status_code in (200, 201), r.text
    return r.json()


def test_office_moves_goods_to_another_place_and_refuses_too_much(page):  # noqa: F811
    srv = page.srv
    loc = call(srv, "GET", "/api/v1/admin/locations")["locations"][0]["id"]
    whs = call(srv, "GET", "/api/v1/inventory/warehouses")
    src = next((w for w in whs if w["location_id"] == loc and w["is_default"]), None) or call(
        srv, "POST", "/api/v1/inventory/warehouses", {"location_id": loc, "code": "W1", "name": "Kohviku ladu",
                                                       "is_default": True})
    call(srv, "POST", "/api/v1/admin/locations", {"code": "SADAM", "name": "Sadama kohvik"})
    item = call(srv, "POST", "/api/v1/inventory/items", {"sku": "LIMPS", "name": "Limonaad", "kind": "resale",
                                                         "uom": "pcs"})
    sup = call(srv, "POST", "/api/v1/inventory/suppliers", {"code": "JOOK", "name": "Jook OÜ"})
    doc = call(srv, "POST", "/api/v1/inventory/documents", {
        "supplier_id": sup["id"], "doc_type": "delivery_note", "doc_no": "J-1", "doc_date": "2026-03-10",
        "warehouse_id": src["id"], "freight_cents": 0, "matches_document_id": None,
        "lines": [{"item_id": item["id"], "qty_micro": 10_000_000, "net_cents": 1000, "vat_rate_bp": 2400}]})
    call(srv, "POST", f"/api/v1/inventory/documents/{doc['id']}/post")

    open_inventory(page)
    page.click('[data-tab="transfers"]')
    page.select_option("#tr-from", label=src["name"])
    page.select_option("#tr-to", label="Sadama kohvik ladu")
    page.select_option("#tr-item", label="Limonaad (tk)")
    page.fill("#tr-qty", "4")
    page.click("#tr-save")
    expect(page.locator("#inv-body")).to_contain_text("Liigutatud 4 tk Limonaad")
    expect(page.locator(".inv-transfers tbody tr")).to_have_count(1)

    page.fill("#tr-qty", "7")                                  # only 6 left
    page.select_option("#tr-item", label="Limonaad (tk)")
    page.click("#tr-save")
    expect(page.locator("#tr-msg")).to_contain_text("Laos pole nii palju")
    expect(page.locator(".inv-transfers tbody tr")).to_have_count(1)

    page.click('[data-tab="stock"]')
    rows = page.locator('.inv-stock tr[data-item="LIMPS"]')
    expect(rows).to_have_count(2)
    expect(page.locator(".inv-stock")).to_contain_text("Sadama kohvik ladu")
    stock = {x["warehouse_id"]: (x["qty_micro"], x["value_cents"])
             for x in call(srv, "GET", "/api/v1/inventory/stock") if x["item_id"] == item["id"]}
    assert sorted(stock.values()) == [(4_000_000, 400), (6_000_000, 600)]
