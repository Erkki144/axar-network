"""Kohapeal / Kaasa at the counter (owner 29.12) the whole way: one press at the till, the cook's ticket, the receipt,
and the office report. The next customer starts at „Kohapeal“. Demo price: Võileib 4,99."""

from __future__ import annotations

import os

import pytest
from playwright.sync_api import expect
from test_cashier_ui import add, open_drawer, wait_quote

SHOTS = os.environ.get('SHOTS')


def chosen(page, button):
    expect(page.locator(button)).to_have_attribute("aria-pressed", "true")


def pay_cash(page):
    wait_quote(page)
    page.locator("#mini-pay" if page.locator("#mini-pay").is_visible() else "#pay-button").click()
    page.click("#confirm-payment")
    expect(page.locator("#receipt")).to_contain_text("KOKKU")


def last_sale(server):
    return server.api("/api/v1/sales")[-1]


@pytest.mark.parametrize("size", [(390, 844), (1180, 820), (1366, 768)])
def test_one_press_takes_the_sale_along(browser, server, size):
    page = browser.new_page(viewport={"width": size[0], "height": size[1]})
    page.goto(server.base)
    open_drawer(page)
    chosen(page, "#dine-here")
    press = "#mini-away" if size[0] < 640 else "#dine-away"
    if size[0] >= 640:
        page.click(press)                                   # said before the first product: it stays
    add(page, "Võileib")
    if size[0] < 640:
        page.click(press)
    chosen(page, "#dine-away")
    page.reload()                                           # the basket and the choice come back together
    chosen(page, "#dine-away")
    if SHOTS:
        page.screenshot(path=f"{SHOTS}/away{size[0]}.png")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    pay_cash(page)
    expect(page.locator("#receipt")).to_contain_text("KAASA")
    assert last_sale(server)["away"] is True
    page.click("#next-customer")
    chosen(page, "#dine-here")
    add(page, "Võileib")
    pay_cash(page)
    expect(page.locator("#receipt")).not_to_contain_text("KAASA")
    assert last_sale(server)["away"] is False
    page.click("#next-customer")
    page.click('[data-mode="kitchen"]')
    kinds = page.locator(".ticket .ticket-kind")
    expect(kinds.filter(has_text="KAASA")).to_have_count(1)
    expect(kinds.filter(has_text="LETT")).to_have_count(1)
    if SHOTS:
        page.screenshot(path=f"{SHOTS}/kds{size[0]}.png")
    page.close()


def test_by_card_and_in_the_office(browser, server):
    page = browser.new_page(viewport={"width": 1366, "height": 768})
    page.goto(server.base)
    open_drawer(page)
    add(page, "Võileib")
    page.click("#dine-away")
    wait_quote(page)
    page.click("#card-button")
    page.click("#bill-confirm")
    expect(page.locator("#receipt")).to_contain_text("KAASA")
    page.click("#next-customer")
    chosen(page, "#dine-here")
    page.goto(f"{server.base}/office/")
    page.click("#office-tab-sales")
    page.click("#sales-by-dining")
    expect(page.locator('#sales-table [data-row="Kaasa"]')).to_contain_text("4,99")
    page.close()


def test_an_emptied_basket_forgets_it_and_a_table_does_not_ask(browser, server):
    page = browser.new_page(viewport={"width": 1366, "height": 768})
    page.goto(server.base)
    open_drawer(page)
    add(page, "Võileib")
    page.click("#dine-away")
    page.locator('#basket-items .cart-row:has-text("Võileib") .qty-btn').first.click()
    expect(page.locator("#basket-items .cart-row")).to_have_count(0)
    chosen(page, "#dine-here")
    page.click('[data-mode="tables"]')
    expect(page.locator("#dining")).to_be_hidden()
    page.close()
