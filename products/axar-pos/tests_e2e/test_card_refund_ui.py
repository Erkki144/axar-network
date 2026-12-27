"""#48 slice 2 in the browser: a card sale is refunded to the card, never as cash.

At a till on a phone (prices include 24 % VAT):

  float 50,00 · quick sale by (simulated) card: 2 x Kohv 2,50 = 5,00
  refund one Kohv to the card                                    2,50
  expected in the till stays 50,00 (no cash moved, no cash refund)
  X report: card 1 sale, received 5,00, refunded −2,50; cash 0 / 0,00 / 0,00
  net 2,50; VAT 0,97 sold − 0,49 refunded (half-up of 0,97 / 2) = 0,48

Each figure is compared with the value worked out by hand above.
"""

from __future__ import annotations

from playwright.sync_api import expect

from test_cashier_ui import add, drawer_action, open_drawer, sales, wait_quote
from test_full_day_ui import cells


def test_card_sale_refunds_to_the_card_and_the_drawer_keeps_its_cash(phone, server):
    errors: list[str] = []
    phone.on("pageerror", lambda e: errors.append(str(e)))
    open_drawer(phone, "50,00")
    add(phone, "Kohv", 2); wait_quote(phone)
    phone.click("#split-button"); phone.click("#method-card"); phone.click("#bill-confirm")
    expect(phone.locator("#receipt")).to_contain_text("5,00")
    phone.click("#next-customer")

    phone.click('[data-mode="manager"]')
    row = phone.locator("#sales-list tr", has_text="Kaart").first
    expect(row.locator(".refund-later")).to_have_count(0)
    row.locator("button", has_text="Tagasta kaardile").click()
    expect(phone.locator("#refund-how")).to_contain_text("samale kaardile")
    phone.locator('button[aria-label="Tagasta veel: Kohv"]').click()
    phone.fill("#refund-reason", "klient muutis meelt")
    phone.click("#confirm-refund")
    expect(phone.locator("#refund-paid")).to_have_text("Kaardile tagasi 2,50 €")
    expect(phone.locator("#refund-receipt")).to_contain_text("Kaardile tagasi")
    expect(phone.locator("#refund-receipt")).not_to_contain_text("Sularahas välja")

    sale = server.api(f"/api/v1/sales/{sales(server)[0]['id']}")
    assert sale["payment_method"] == "card" and sale["lines"][0]["refunded_quantity"] == 1
    refunds = server.api(f"/api/v1/sales/{sale['id']}/refunds")
    assert [(r["payment_method"], r["total_cents"], r["cash_paid_cents"]) for r in refunds] == [("card", 250, 0)]
    reg = server.api("/api/v1/registers")[0]["id"]
    drawer = server.api(f"/api/v1/registers/{reg}/drawer")["drawer"]
    assert (drawer["expected_cents"], drawer["cash_refunds_cents"]) == (5000, 0)

    phone.locator("#modal-content button", has_text="Valmis").click()
    drawer_action(phone, "x-report")
    x = phone.locator("#closing-report")
    expect(x).to_have_attribute("data-kind", "X")
    cells(x, "m-card", "1", "5,00 €", "−2,50 €")                       # refunds are shown negative
    cells(x, "m-cash", "0", "0,00 €", "0,00 €")
    cells(x, "refunds", "−2,50 €")
    cells(x, "net", "2,50 €")
    cells(x, "vat", "0,48 €")                     # 0,97 sold − half_up(0,97 / 2) = 0,49 refunded
    expect(x.locator('[data-row^="cash-"]', has_text="Oodatud kassas")).to_contain_text("50,00 €")
    assert errors == []
