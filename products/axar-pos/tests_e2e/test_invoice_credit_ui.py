"""#48 in the browser: a sale paid by bank transfer is refunded by crediting its invoice.

At a till on a phone (prices include 24 % VAT):

  float 50,00 · quick sale on invoice (transfer): 2 x Kohv 2,50 = 5,00, open 5,00
  credit one Kohv in Vahetus ("Krediteeri arve…")              2,50
  expected: "Arvelt maha 2,50 €"; invoice credited 2,50, still owed 2,50, status issued
  the till keeps 50,00 (no cash moved)
  X report: transfer 1 sale, 5,00, refunded −2,50; refunds −2,50; net 2,50
  after the customer pays the rest (bank 2,50): crediting the other Kohv is refused in
  Estonian ("juba (osaliselt) tasutud"), nothing changes

Each figure is compared with the value worked out by hand above.
"""

from __future__ import annotations

import httpx
from playwright.sync_api import expect

from conftest import HEADERS
from test_cashier_ui import add, drawer_action, open_drawer, sales, wait_quote
from test_full_day_ui import cells


def test_transfer_sale_is_credited_on_its_invoice_and_no_cash_moves(phone, server):
    open_drawer(phone, "50,00")
    add(phone, "Kohv", 2); wait_quote(phone)
    phone.click("#split-button"); phone.click("#method-transfer")
    phone.fill("#bill-customer", "OÜ Klient")
    phone.click("#bill-confirm")
    expect(phone.locator("#receipt")).to_contain_text("5,00")
    phone.click("#next-customer")

    phone.click('[data-mode="manager"]')
    row = phone.locator("#sales-list tr", has_text="Ülekanne").first
    expect(row.locator(".refund-later")).to_have_count(0)
    row.locator("button", has_text="Krediteeri arve").click()
    expect(phone.locator("#refund-how")).to_contain_text("Kreeditarve: raha ei liigu")
    phone.locator('button[aria-label="Tagasta veel: Kohv"]').click()
    phone.fill("#refund-reason", "klient muutis meelt")
    phone.click("#confirm-refund")
    expect(phone.locator("#refund-paid")).to_have_text("Arvelt maha 2,50 €")
    expect(phone.locator("#refund-receipt")).to_contain_text("Arvelt maha (kreedit)")
    expect(phone.locator("#refund-receipt")).not_to_contain_text("Sularahas välja")

    inv = server.api("/api/v1/receivables/invoices")[0]
    assert (inv["amount_cents"], inv["paid_cents"], inv["credited_cents"], inv["outstanding_cents"], inv["status"]) \
        == (500, 0, 250, 250, "issued")
    reg = server.api("/api/v1/registers")[0]["id"]
    drawer = server.api(f"/api/v1/registers/{reg}/drawer")["drawer"]
    assert (drawer["expected_cents"], drawer["cash_refunds_cents"]) == (5000, 0)

    phone.locator("#modal-content button", has_text="Valmis").click()
    drawer_action(phone, "x-report")
    x = phone.locator("#closing-report")
    cells(x, "m-transfer", "1", "5,00 €", "−2,50 €")
    cells(x, "refunds", "−2,50 €")
    cells(x, "net", "2,50 €")
    phone.keyboard.press("Escape"); expect(phone.locator("#modal")).to_be_hidden()

    # The customer pays what is still owed; the other Kohv can no longer be credited.
    r = httpx.post(f"{server.base}/api/v1/receivables/bank-import", headers={**HEADERS, "X-Role": "manager"}, timeout=5, json={"lines": [
        {"bank_tx_id": "E2E-1", "booked_date": "2026-12-17", "amount_cents": 250,
         "reference": inv["reference_no"], "payer": "OÜ Klient"}]})
    assert r.status_code == 200 and r.json()[0]["status"] == "matched", r.text
    phone.click('[data-mode="express"]'); phone.click('[data-mode="manager"]')
    phone.locator("#sales-list tr", has_text="Ülekanne").first.locator("button", has_text="Krediteeri arve").click()
    phone.locator('button[aria-label="Tagasta veel: Kohv"]').click()
    phone.fill("#refund-reason", "veel üks")
    phone.click("#confirm-refund")
    expect(phone.locator("#modal-content")).to_contain_text("juba (osaliselt) tasutud")
    inv = server.api("/api/v1/receivables/invoices")[0]
    assert (inv["paid_cents"], inv["credited_cents"], inv["outstanding_cents"], inv["status"]) == (250, 250, 0, "paid")
    sale = server.api(f"/api/v1/sales/{sales(server)[0]['id']}")
    assert sale["lines"][0]["refunded_quantity"] == 1
