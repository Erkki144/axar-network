"""F62: a waiter's open bill keeps its price on the screen, at payment and on the receipt when the office
changes the price meanwhile; the next bill has the new one."""

from __future__ import annotations

import httpx
from playwright.sync_api import expect

from test_catalog_ui import second
from test_cashier_ui import add, open_drawer, wait_quote

MANAGER = {"X-Tenant-ID": "demo", "X-Cashier-ID": "juhataja", "X-Role": "manager"}


def reprice(srv, name, cents):
    pid = next(p["id"] for p in srv.api("/api/v1/products") if p["name"] == name)
    v = httpx.post(f"{srv.base}/api/v1/pricing/prices", json={"product_id": pid, "price_cents": cents},
                   headers=MANAGER, timeout=5)
    assert v.status_code == 201, v.text
    second(srv, "POST", f"/api/v1/pricing/prices/{v.json()['id']}/approve", {})


def table(page, no):
    page.click('[data-mode="tables"]')
    page.locator("#table-grid .table-card", has_text=f"Laud {no}").click()


def test_an_open_bill_keeps_its_price(phone, server):
    open_drawer(phone)
    table(phone, "01")
    add(phone, "Päevasupp", 1)
    wait_quote(phone)
    reprice(server, "Päevasupp", 700)
    phone.reload()
    table(phone, "01")
    row = phone.locator('#basket-items .cart-row:has-text("Päevasupp")')
    expect(row.locator(".cart-detail")).to_contain_text("5,90 € / tk")
    add(phone, "Päevasupp", 1)
    wait_quote(phone)
    expect(row.locator(".cart-price")).to_have_text("11,80 €")
    phone.click("#card-button")
    expect(phone.locator("#bill-remaining")).to_have_text("11,80 €")
    phone.click("#bill-confirm")
    expect(phone.locator("#receipt")).to_contain_text("11,80")
    assert server.api("/api/v1/sales")[0]["total_cents"] == 1180
    phone.reload()
    table(phone, "02")
    add(phone, "Päevasupp", 1)
    wait_quote(phone)
    expect(row.locator(".cart-detail")).to_be_hidden()               # one at the menu's price: the sum says it all
    expect(row.locator(".cart-price")).to_have_text("7,00 €")
