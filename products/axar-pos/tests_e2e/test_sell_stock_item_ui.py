"""Button audit G8 part 2 (15.12): a bottle bought on an invoice is sold from stock, all set up in the office.

Found: the office could only make recipes; a bottled drink never left the stock when sold and could
never go back on a refund, because every new item became an ingredient and linking was API only."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from test_cashier_ui import add, open_drawer, wait_quote
from test_inventory_ui import open_inventory, open_till, page  # noqa: F401  (fixture)


def buy(p, no, name, qty, net, kind=None, uom=None):
    p.locator('[data-tab="invoices"]').click()
    p.click("#new-invoice")
    if p.locator("#inv-supplier option", has_text="Joogid OÜ").count():
        p.select_option("#inv-supplier", label="Joogid OÜ")
    else:
        p.select_option("#inv-supplier", "new")
        p.fill("#inv-new-supplier", "Joogid OÜ")
    p.fill("#inv-no", no)
    line = p.locator(".inv-line").first
    line.locator(".inv-item").select_option("new")
    line.locator(".inv-new-item").fill(name)
    if uom:
        line.locator(".inv-new-uom").select_option(uom)
    if kind:
        line.locator(".inv-new-kind").select_option(kind)
    line.locator(".inv-qty").fill(qty)
    line.locator(".inv-net").fill(net)
    p.click("#inv-save")
    p.locator(f"tr[data-doc='{no}'] .inv-post").click()
    expect(p.locator(f"tr[data-doc='{no}']").first).to_contain_text("Kinnitatud")


def stock_row(p, name):
    p.locator('[data-tab="stock"]').click()
    return p.locator(f"tr[data-item]:has(:text-is('{name}'))")


def test_bottle_is_linked_sold_refunded_to_stock_and_unlinked(page):  # noqa: F811
    p = page
    open_inventory(p)
    buy(p, "J-1", "Veepudel", "10", "10,00", kind="resale")            # resale goods are counted in pieces by themselves
    buy(p, "J-2", "Vana pudel", "5", "10,00", uom="pcs")               # entered the old way: an ingredient
    expect(stock_row(p, "Veepudel")).to_contain_text("10 tk")

    p.locator('[data-tab="recipes"]').click()
    p.locator(".inv-offer[data-offer='Mineraalvesi 0,5 l']").click()
    p.click("#link-save")
    expect(p.locator("#link-msg")).to_contain_text("Vali laokaup")
    p.select_option("#link-item", label="Veepudel")
    p.dblclick("#link-save")
    offer = p.locator(".inv-offer[data-offer='Mineraalvesi 0,5 l']")
    expect(offer).to_contain_text("laokaup")
    p.reload()                                                         # kept on the server
    p.click('[data-tab="invoices"]')
    p.locator('[data-tab="recipes"]').click()
    offer.click()
    expect(p.locator("#stock-link")).to_contain_text("Iga müük võtab laost 1 tk: Veepudel")

    open_till(p)
    open_drawer(p)
    add(p, "Mineraalvesi 0,5 l", 3)
    wait_quote(p)
    p.click("#pay-button")
    p.fill("#tender-input", "20,00")
    p.dblclick("#confirm-payment")                                     # an impatient double click sells once
    p.click("#next-customer")
    p.click('[data-mode="manager"]')
    p.locator("#sales-list button", has_text="Tagasta").first.click()
    p.locator('button[aria-label="Tagasta veel: Mineraalvesi 0,5 l"]').click()
    p.locator(".refund-disposition").select_option("restock")
    p.fill("#refund-reason", "pudel avamata")
    p.dblclick("#confirm-refund")                                      # ... and refunds once
    expect(p.locator("#refund-paid")).to_be_visible()

    open_inventory(p)                                                  # 10 - 3 + 1 at 1,00 € each
    row = stock_row(p, "Veepudel")
    expect(row).to_contain_text("8 tk")
    expect(row).to_contain_text("8,00 €")
    row.locator("button").click()                                      # the card: each step exactly once
    for kind, qty in (("receipt", "10 tk"), ("sale_consumption", "−3 tk"), ("refund_restock", "1 tk")):
        expect(p.locator(f"tr[data-kind='{kind}']")).to_have_count(1)
        expect(p.locator(f"tr[data-kind='{kind}']")).to_contain_text(qty)

    # Open the stored source of each movement. The return must display its
    # own receipt and cite exactly the original receipt shown on the sale row.
    sale = p.locator("tr[data-kind='sale_consumption']")
    sale.get_by_text("Müügitšekk", exact=True).click()
    sale_doc = sale.locator("pre")
    expect(sale_doc).to_contain_text("Mineraalvesi 0,5 l")
    match = re.search(r"Tšekk nr (\d+)", sale_doc.inner_text())
    assert match, sale_doc.inner_text()
    refund = p.locator("tr[data-kind='refund_restock']")
    refund.get_by_text("Tagastustšekk", exact=True).click()
    expect(refund.locator("pre")).to_contain_text(f"Algne tšekk nr {match[1]}")
    expect(refund.locator("pre")).to_contain_text("pudel avamata")
    received = p.locator("tr[data-kind='receipt']")
    received.get_by_text("Ostudokument", exact=True).click()
    source = received.locator(".movement-document")
    expect(source).to_contain_text("Ostuarve J-1")
    expect(source).to_contain_text("Joogid OÜ")
    expect(source.locator(".movement-document-line")).to_contain_text("Veepudel")
    expect(source.locator(".movement-document-line")).to_contain_text("10 tk")
    expect(source).not_to_contain_text("J-2")

    # another item, entered as an ingredient: the choice says what happens, one click does it
    p.locator('[data-tab="recipes"]').click()
    p.locator(".inv-offer[data-offer='Mineraalvesi 0,5 l']").click()
    p.select_option("#link-item", label="Vana pudel (praegu tooraine, märgitakse müügikaubaks)")
    p.click("#link-save")
    expect(p.locator("#stock-link")).to_contain_text("1 tk: Vana pudel")
    p.click("#link-remove")
    expect(p.locator(".inv-offer[data-offer='Mineraalvesi 0,5 l']")).to_contain_text("laoga sidumata")
    expect(p.locator("#recipe-lines")).to_be_visible()                 # a recipe can be written again
    expect(p.locator("#link-item")).to_contain_text("Vana pudel")
    expect(p.locator("#link-item")).not_to_contain_text("praegu tooraine")


def test_refund_uses_sale_time_stock_mode_after_office_unlinks_offer(page):  # noqa: F811
    p = page
    open_inventory(p)
    buy(p, "HISTORY-1", "Veepudel", "10", "10,00", kind="resale")
    p.locator('[data-tab="recipes"]').click()
    offer = p.locator(".inv-offer[data-offer='Mineraalvesi 0,5 l']")
    offer.click()
    p.select_option("#link-item", label="Veepudel")
    p.click("#link-save")
    expect(offer).to_contain_text("laokaup")

    open_till(p)
    open_drawer(p)
    add(p, "Mineraalvesi 0,5 l", 2)
    wait_quote(p)
    p.click("#pay-button")
    p.fill("#tender-input", "20,00")
    p.click("#confirm-payment")
    p.click("#next-customer")
    open_inventory(p)
    expect(stock_row(p, "Veepudel")).to_contain_text("8 tk")
    p.locator('[data-tab="recipes"]').click()
    offer.click()
    p.click("#link-remove")
    expect(offer).to_contain_text("laoga sidumata")

    open_till(p)
    p.click('[data-mode="manager"]')
    p.locator("#sales-list button", has_text="Tagasta").first.click()
    p.locator('button[aria-label="Tagasta veel: Mineraalvesi 0,5 l"]').click()
    p.locator(".refund-disposition").select_option("restock")
    p.fill("#refund-reason", "pudel on avamata")
    p.click("#confirm-refund")
    expect(p.locator("#refund-paid")).to_be_visible()
    open_inventory(p)
    row = stock_row(p, "Veepudel")
    expect(row).to_contain_text("9 tk")
    expect(row).to_contain_text("9,00 €")
