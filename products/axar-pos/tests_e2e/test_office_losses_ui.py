"""Button audit G9 (14.12.2026): the losses the till records are read back in the office.

At the till a returned bottle is written off ("Maha kanda", with the refund's reason) and a soup the
kitchen already had is voided ("Muu põhjus: kõrbes"). Both were stored with reasons and approvers but no
screen showed them afterwards. The office "Kaod" tab now lists them for a period, per product and
line by line, and they are still there after a reload; a day without losses says so.
"""

from __future__ import annotations

import time

import httpx
from playwright.sync_api import expect

from conftest import HEADERS
from test_cashier_ui import add, open_drawer, pay
from test_inventory_ui import page  # noqa: F401 - fixture (server with the event worker)
from test_void_ui import sent_soup

MGR = {**HEADERS, "X-Role": "manager"}


def post(srv, path, body):
    r = httpx.post(f"{srv.base}{path}", json=body, headers=MGR, timeout=5)
    assert r.status_code in (200, 201), r.text
    return r.json()


def stocked_water(srv):
    """Mineral water sold from a stocked bottle, so a returned one can be written off."""
    loc = next(r for r in srv.api("/api/v1/registers") if r["code"] == "KASSA1")["location"]["id"]
    wh = post(srv, "/api/v1/inventory/warehouses", {"location_id": loc, "code": "W1", "name": "Ladu", "is_default": True})
    bottle = post(srv, "/api/v1/inventory/items", {"sku": "VESIPUDEL", "name": "Vesi pudel", "kind": "resale", "uom": "pcs"})
    sup = post(srv, "/api/v1/inventory/suppliers", {"code": "VESI", "name": "Vesi OÜ"})
    doc = post(srv, "/api/v1/inventory/documents", {
        "supplier_id": sup["id"], "doc_type": "delivery_note", "doc_no": "V-1", "doc_date": "2026-03-10",
        "warehouse_id": wh["id"], "freight_cents": 0, "matches_document_id": None,
        "lines": [{"item_id": bottle["id"], "qty_micro": 10_000_000, "net_cents": 1000, "vat_rate_bp": 2400}]})
    post(srv, f"/api/v1/inventory/documents/{doc['id']}/post", None)
    water = next(p for p in srv.api("/api/v1/products") if p["sku"] == "VESI")
    post(srv, "/api/v1/inventory/sell-item", {"product_id": water["id"], "item_id": bottle["id"]})


def losses(srv):
    return httpx.get(f"{srv.base}/api/v1/admin/losses", headers=MGR, timeout=5).json()


def test_a_written_off_return_and_a_kitchen_void_show_in_the_office(page):
    srv = page.srv
    stocked_water(srv)
    page.reload()
    page.wait_for_selector("#product-grid .product")
    open_drawer(page)
    add(page, "Mineraalvesi 0,5 l", 2)
    pay(page, "10,00")
    page.click("#next-customer")

    # The return: one bottle back, opened - written off with the refund's reason.
    page.click('[data-mode="manager"]')
    page.locator("#sales-list button", has_text="Tagasta").first.click()
    page.locator('button[aria-label="Tagasta veel: Mineraalvesi 0,5 l"]').click()
    page.fill("#refund-reason", "pudel lekkis")
    page.locator(".refund-disposition").select_option("waste")
    page.click("#confirm-refund")
    expect(page.locator("#refund-paid")).to_be_visible()
    page.keyboard.press("Escape")

    # The void: two soups sent to the kitchen, one burnt ("Muu põhjus" with words).
    page.click('[data-mode="express"]')
    sent_soup(page, 2)
    page.locator('#basket-items .cart-row:has-text("Päevasupp") .void-btn').click()
    page.locator('.void-reasons [data-reason="OTHER"]').click()
    page.fill("#void-text", "kõrbes")
    page.click("#void-confirm")
    expect(page.locator("#order-message")).to_contain_text("Tühistatud 1 × Päevasupp")
    for _ in range(50):
        if losses(srv)["totals"]["voids"] == 1 and losses(srv)["totals"]["waste_lines"] == 1:
            break
        time.sleep(0.1)

    page.goto(f"{srv.base}/office/")
    page.click("#office-tab-losses")
    totals = page.locator("#losses-totals")
    expect(totals.locator('[data-fig="voids"] dd')).to_have_text("1 tk (1 korda)")
    expect(totals.locator('[data-fig="waste"] dd')).to_contain_text("(1 tk)")
    waste = page.locator("#losses-waste li")
    expect(waste).to_have_count(1)
    expect(waste).to_contain_text("Mineraalvesi 0,5 l × 1")
    expect(waste).to_contain_text("tagastus: pudel lekkis")
    voids = page.locator("#losses-voids li")
    expect(voids).to_have_count(1)
    expect(voids).to_contain_text("Päevasupp × 1")
    expect(voids).to_contain_text("Muu põhjus: kõrbes")
    expect(voids).to_contain_text("Laud 01")
    expect(page.locator("#losses-products li")).to_have_count(2)

    page.reload()                                                       # read back from the server
    page.click("#office-tab-losses")
    expect(page.locator("#losses-voids li")).to_have_count(1)
    expect(page.locator("#losses-waste li")).to_have_count(1)

    page.click("#losses-yesterday")                                     # a day without losses says so
    expect(page.locator("#office-body")).to_contain_text("kadusid pole")
    expect(page.locator("#losses-voids")).to_have_count(0)
    page.click("#losses-week")
    expect(page.locator("#losses-voids li")).to_have_count(1)
