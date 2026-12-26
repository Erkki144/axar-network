"""24.12 audit: an unanswered sale with a kitchen note, and an unanswered refund with goods put back
or thrown away, are recovered after a reload. The journal called both "corrupt": the cashier could
only discard them and record the money a second time."""

from __future__ import annotations

import httpx
import pytest
from playwright.sync_api import expect

from conftest import HEADERS
from test_cashier_ui import add, open_drawer, pay, sales
from test_crash_recovery import PENDING, drawer, drop_first_response
from test_line_notes_ui import note

MANAGER = {**HEADERS, "X-Role": "manager"}


def recover(p, keys):
    p.reload()
    p.wait_for_selector("#recovery")
    expect(p.locator("#recovery")).not_to_contain_text("loetamatu")
    p.click("#recover-retry")
    p.wait_for_function(f"localStorage.getItem('{PENDING}') === null")
    assert len(keys) == 2 and keys[0] == keys[1]


def test_an_unanswered_sale_with_a_kitchen_note_is_recovered(phone, server):
    open_drawer(phone)
    keys = drop_first_response(phone, "**/api/v1/sales/cash")
    add(phone, "Võileib")
    note(phone, "Võileib", text="ilma sibulata")
    pay(phone, "10,00")
    expect(phone.locator(".pay-state.unconfirmed")).to_be_visible()
    recover(phone, keys)
    assert len(sales(server)) == 1


def sell_from_stock(srv):
    """Ten bottles in stock, and the till's mineral water is one of them."""
    def post(path, body):
        r = httpx.post(f"{srv.base}/api/v1/inventory/{path}", json=body, headers=MANAGER, timeout=5)
        assert r.status_code in (200, 201), r.text
        return r.json()

    loc = srv.api("/api/v1/registers")[0]["location"]["id"]
    wh = post("warehouses", {"location_id": loc, "code": "W1", "name": "Ladu", "is_default": True})
    bottle = post("items", {"sku": "VESIPUDEL", "name": "Vesi pudel", "kind": "resale", "uom": "pcs"})
    sup = post("suppliers", {"code": "VESI", "name": "Vesi OÜ"})
    doc = post("documents", {
        "supplier_id": sup["id"], "doc_type": "delivery_note", "doc_no": "V-1", "doc_date": "2026-03-10",
        "warehouse_id": wh["id"], "freight_cents": 0, "matches_document_id": None,
        "lines": [{"item_id": bottle["id"], "qty_micro": 10_000_000, "net_cents": 1000, "vat_rate_bp": 2400}]})
    post(f"documents/{doc['id']}/post", None)
    water = next(p for p in srv.api("/api/v1/products") if p["sku"] == "VESI")
    post("sell-item", {"product_id": water["id"], "item_id": bottle["id"]})


@pytest.mark.parametrize("choice", ["restock", "waste"])
def test_an_unanswered_refund_with_goods_is_recovered(phone, server, choice):
    open_drawer(phone)
    sell_from_stock(server)
    phone.reload()
    phone.wait_for_selector("#product-grid .product")
    add(phone, "Mineraalvesi 0,5 l")
    pay(phone, "10,00")
    phone.click("#next-customer")
    phone.click('[data-mode="manager"]')
    before = drawer(server)["expected_cents"]
    keys = drop_first_response(phone, "**/api/v1/sales/*/refunds")
    phone.locator("#sales-list button", has_text="Tagasta").first.click()
    phone.locator('button[aria-label="Tagasta veel: Mineraalvesi 0,5 l"]').click()
    phone.locator(".refund-disposition").select_option(choice)
    phone.fill("#refund-reason", "klient ei soovinud " + "x" * 250)      # longer than the waste reason may be
    phone.click("#confirm-refund")
    expect(phone.locator(".pay-state.unconfirmed")).to_be_visible()
    recover(phone, keys)
    assert drawer(server)["expected_cents"] == before - 180                      # paid out exactly once
