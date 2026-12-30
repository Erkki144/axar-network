"""#60 S1: write-off and stocktake (inventuur) in the office browser.

10 pcs at € 1.00 net arrive. The office writes off 2 pcs as spoiled (€ 2.00, an expense), then
counts the warehouse blind: 7 pcs are found where the book says 8. Posting books a € 1.00 loss and
leaves 7 pcs worth € 7.00. A second count that finds 0 needs an explicit "yes, 0" and is then
cancelled: nothing changes.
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


def stock_of(srv, item_id):
    return [(x["qty_micro"], x["value_cents"]) for x in call(srv, "GET", "/api/v1/inventory/stock")
            if x["item_id"] == item_id]


def test_office_writes_off_counts_blind_and_posts_the_difference(page):  # noqa: F811
    srv = page.srv
    page.on("dialog", lambda d: d.accept())
    loc = call(srv, "GET", "/api/v1/admin/locations")["locations"][0]["id"]
    whs = call(srv, "GET", "/api/v1/inventory/warehouses")
    wh = next((w for w in whs if w["location_id"] == loc and w["is_default"]), None) or call(
        srv, "POST", "/api/v1/inventory/warehouses", {"location_id": loc, "code": "W1", "name": "Kohviku ladu",
                                                       "is_default": True})
    item = call(srv, "POST", "/api/v1/inventory/items", {"sku": "LIMPS", "name": "Limonaad", "kind": "resale",
                                                         "uom": "pcs"})
    sup = call(srv, "POST", "/api/v1/inventory/suppliers", {"code": "JOOK", "name": "Jook OÜ"})
    doc = call(srv, "POST", "/api/v1/inventory/documents", {
        "supplier_id": sup["id"], "doc_type": "delivery_note", "doc_no": "J-1", "doc_date": "2026-03-10",
        "warehouse_id": wh["id"], "freight_cents": 0, "matches_document_id": None,
        "lines": [{"item_id": item["id"], "qty_micro": 10_000_000, "net_cents": 1000, "vat_rate_bp": 2400}]})
    call(srv, "POST", f"/api/v1/inventory/documents/{doc['id']}/post")

    open_inventory(page)
    page.click('[data-tab="writeoffs"]')
    page.select_option("#wo-wh", label=wh["name"])
    page.select_option("#wo-item", label="Limonaad (tk)")
    page.select_option("#wo-reason", value="other")
    page.fill("#wo-qty", "2")
    page.click("#wo-save")
    expect(page.locator("#wo-msg")).to_contain_text("Kirjuta, mis juhtus")     # 'other' needs a note
    page.select_option("#wo-reason", value="spoiled")
    page.click("#wo-save")
    expect(page.locator("#inv-body")).to_contain_text("Maha kantud: Limonaad 2 tk")
    expect(page.locator(".inv-writeoffs tbody tr")).to_have_count(1)
    expect(page.locator(".inv-writeoffs")).to_contain_text("Riknenud")
    assert stock_of(srv, item["id"]) == [(8_000_000, 800)]

    page.click('[data-tab="counts"]')
    page.select_option("#cnt-wh", label=wh["name"])
    page.fill("#cnt-note", "kuu lõpp")
    page.click("#cnt-new")
    lines = page.locator(".inv-count-lines")
    expect(lines).to_be_visible()
    expect(page.locator(".inv-count-lines thead")).not_to_contain_text("Arvel")   # blind: no book quantity
    row = page.locator('.inv-count-lines tr[data-item="LIMPS"]')
    row.locator(".cnt-qty").fill("7")
    row.locator(".cnt-qty").press("Tab")                                            # nothing else to press: it is saved
    expect(page.locator("#cnt-saved")).to_have_text("Kõik loetu on salvestatud.")
    assert stock_of(srv, item["id"]) == [(8_000_000, 800)]
    page.uncheck("#cnt-blind")
    expect(page.locator(".inv-count-lines thead")).to_contain_text("Arvel")
    expect(row.locator(".cnt-diff")).to_contain_text("−1 tk")
    page.click("#cnt-check")
    expect(page.locator("#cnt-review")).to_contain_text("Limonaad: arvel 8 tk, loetud 7 tk, vahe −1 tk")
    page.click("#cnt-post")
    expect(page.locator("#inv-body")).to_contain_text("puudujääk 1,00")
    expect(page.locator("#inv-body")).to_contain_text("Kinnitatud")
    assert stock_of(srv, item["id"]) == [(7_000_000, 700)]

    # second count: 0 needs "yes, 0"; then cancelled -> nothing changes
    page.click("#cnt-back")
    page.click("#cnt-new")
    row = page.locator('.inv-count-lines tr[data-item="LIMPS"]')
    row.locator(".cnt-qty").fill("0")
    expect(row.locator(".cnt-zero")).to_be_visible()
    page.click("#cnt-check")
    expect(page.locator("#cnt-view-msg")).to_contain_text("jah, 0")
    expect(page.locator("#cnt-post")).to_have_count(0)
    page.click("#cnt-cancel")
    expect(page.locator("#inv-body")).to_contain_text("Inventuur tühistatud")
    expect(page.locator('.inv-counts tr[data-status="cancelled"]')).to_have_count(1)
    expect(page.locator('.inv-counts tr[data-status="posted"]')).to_have_count(1)
    assert stock_of(srv, item["id"]) == [(7_000_000, 700)]
