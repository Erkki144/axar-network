"""#48 slice 3 in the browser: a mixed sale is refunded card first, the rest in cash.

At a till on a phone (prices include 24 % VAT, cash rounds to 5 cents):

  float 50,00 · quick sale 2 x Kohv 2,50 = 5,00 paid 3,00 cash + 2,00 card
  refund one Kohv 2,50   -> card 2,00 (all of the card part) + cash 0,50
  expected in the till: 50,00 + 3,00 - 0,50 = 52,50
  X report: cash 1 sale, 3,00 received, -0,50 refunded; card 1 sale, 2,00, -2,00
  refunds -2,50, net 2,50

Each figure is compared with the value worked out by hand above.
"""

from __future__ import annotations

from playwright.sync_api import expect

from test_bill_payments_ui import tender
from test_cashier_ui import add, drawer_action, open_drawer, sales, wait_quote
from test_full_day_ui import cells


def test_mixed_sale_refunds_card_first_then_cash(phone, server):
    errors: list[str] = []
    phone.on("pageerror", lambda e: errors.append(str(e)))
    open_drawer(phone, "50,00")
    add(phone, "Kohv", 2); wait_quote(phone)
    phone.click("#split-button")
    expect(phone.locator("#bill-total")).to_have_text("5,00 €")
    tender(phone, "cash", "3,00", tendered="3,00")
    expect(phone.locator("#bill-remaining")).to_have_text("2,00 €")
    tender(phone, "card", "2,00")
    expect(phone.locator("#receipt")).to_contain_text("5,00")
    phone.click("#next-customer")

    phone.click('[data-mode="manager"]')
    row = phone.locator("#sales-list tr", has_text="Segamakse").first
    expect(row.locator(".refund-later")).to_have_count(0)
    row.locator("button", has_text="Tagasta").click()
    expect(phone.locator("#refund-how")).to_contain_text("esmalt samale kaardile")
    phone.locator('button[aria-label="Tagasta veel: Kohv"]').click()
    phone.fill("#refund-reason", "klient muutis meelt")
    phone.click("#confirm-refund")
    expect(phone.locator("#refund-paid")).to_have_text("Kaardile tagasi 2,00 € · Välja 0,50 €")
    expect(phone.locator("#refund-receipt")).to_contain_text("Kaardile tagasi")
    expect(phone.locator("#refund-receipt")).to_contain_text("Sularahas välja")

    sale = server.api(f"/api/v1/sales/{sales(server)[0]['id']}")
    refunds = server.api(f"/api/v1/sales/{sale['id']}/refunds")
    assert [(r["payment_method"], r["total_cents"], r["card_refund_cents"], r["cash_paid_cents"])
            for r in refunds] == [("mixed", 250, 200, 50)]
    reg = server.api("/api/v1/registers")[0]["id"]
    assert server.api(f"/api/v1/registers/{reg}/drawer")["drawer"]["expected_cents"] == 5250

    phone.locator("#modal-content button", has_text="Valmis").click()
    drawer_action(phone, "x-report")
    x = phone.locator("#closing-report")
    expect(x).to_have_attribute("data-kind", "X")
    cells(x, "m-cash", "1", "3,00 €", "−0,50 €")
    cells(x, "m-card", "1", "2,00 €", "−2,00 €")
    cells(x, "refunds", "−2,50 €")
    cells(x, "net", "2,50 €")
    expect(x.locator('[data-row^="cash-"]', has_text="Oodatud kassas")).to_contain_text("52,50 €")
    assert errors == []
