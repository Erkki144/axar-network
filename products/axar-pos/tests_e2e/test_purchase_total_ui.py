"""Filling a purchase: the sum grows with the lines, the paper is compared, and the list shows the same numbers."""

from __future__ import annotations

from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_stock_forms_ui import add_goods, tab


def line(p, i, goods, qty, net, vat):
    row = p.locator(".inv-line").nth(i)
    row.locator(".inv-item").select_option(label=goods)
    row.locator(".inv-qty").fill(qty)
    row.locator(".inv-net").fill(net)
    row.locator(".inv-vat").select_option(vat)


def test_the_paper_is_compared_while_the_invoice_is_filled(page):  # noqa: F811
    p = page
    open_inventory(p)
    add_goods(p, "Jahu", "Kartul")
    tab(p, "invoices")
    p.click("#new-invoice")
    sums, fits = p.locator("#inv-sums"), p.locator("#inv-fits")
    expect(sums).to_contain_text("Kokku km-ta 0,00")
    p.select_option("#inv-supplier", "new")
    p.fill("#inv-new-supplier", "Talu OÜ")
    p.fill("#inv-no", "T-77")
    line(p, 0, "Jahu (kg)", "10", "10,02", "2400")               # VAT 2,4048 -> 2,40
    p.click("#inv-add-line")
    line(p, 1, "Kartul (kg)", "5", "0,52", "2400")               # VAT 0,1248 -> 0,12; on the sum it would be 2,53
    p.fill("#inv-freight", "3,50")
    expect(sums).to_have_text("Kokku km-ta 14,04 € · sh transport 3,50 € · kaubad km-ga 13,06 €", use_inner_text=True)

    p.fill("#inv-paper", "15,04")
    expect(fits).to_have_text("Paberil on 1,00 € rohkem", use_inner_text=True)
    p.click("#inv-save")
    expect(p.locator(".dialog-error")).to_contain_text("Paranda summa")
    expect(p.locator("#inv-paper")).to_be_focused()
    p.click("#inv-add-line")
    line(p, 2, "Kartul (kg)", "1", "1,00", "2400")
    expect(fits).to_have_text("✓ Klapib")
    p.locator(".inv-line").nth(2).get_by_role("button", name="Eemalda rida").click()       # the sum follows a line taken away
    expect(fits).to_have_text("Paberil on 1,00 € rohkem", use_inner_text=True)
    p.fill("#inv-freight", "3,x")
    expect(sums).to_contain_text("ei ole loetav")
    expect(fits).to_have_text("")
    p.fill("#inv-freight", "3,50")
    p.fill("#inv-paper", "14,04")
    expect(fits).to_have_text("✓ Klapib")
    p.click("#inv-save")

    row = p.locator("tr", has_text="T-77").first
    expect(row).to_contain_text("14,04")                          # the list adds up as the form did
    expect(row).to_contain_text("sh transport 3,50")
    expect(row).to_contain_text("13,06")
