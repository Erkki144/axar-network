"""A discount on a counter sale and on a whole table bill (owner 29.12): given once, seen in the sum before paying,
printed on the receipt. The next customer starts without it. Demo price: Võileib 4,99, Kohv 2,50."""

from __future__ import annotations

import os

import pytest
from playwright.sync_api import expect
from test_cashier_ui import add, open_drawer, wait_quote
from test_server_auth import auth_server, login, till  # noqa: F401  (fixtures)

SHOTS = os.environ.get("SHOTS")


def shot(page, name):
    if SHOTS:
        page.screenshot(path=f"{SHOTS}/{name}.png")


def give(page, pct, reason="STAFF"):
    page.click("#bill-discount")
    page.click(f'[data-pct="{pct}"]')
    page.click(f'[data-reason="{reason}"]')
    page.click("#discount-save")
    expect(page.locator("#modal")).to_be_hidden()
    wait_quote(page)


def start(browser, server, size=(1366, 768)):
    page = browser.new_page(viewport={"width": size[0], "height": size[1]})
    page.goto(server.base)
    open_drawer(page)
    return page


@pytest.mark.parametrize("size", [(390, 844), (1366, 768)])
def test_a_counter_sale_in_cash(browser, server, size):
    page = start(browser, server, size)
    add(page, "Võileib")
    give(page, 20)                                                       # 4,99 - 1,00
    shot(page, f"counter{size[0]}")
    expect(page.locator("#subtotal")).to_have_text("3,99 €")
    expect(page.locator("#discount-sum")).to_contain_text("1,00 €")
    expect(page.locator("#bill-discount")).to_contain_text("−20 % · töötaja")
    add(page, "Kohv")                                                    # what comes later has it too: 2,50 - 0,50
    wait_quote(page)
    expect(page.locator("#subtotal")).to_have_text("5,99 €")
    page.reload()
    wait_quote(page)
    expect(page.locator("#subtotal")).to_have_text("5,99 €")
    page.click("#pay-button")
    expect(page.locator("#payment-due")).to_have_text("6,00 €")
    page.click("#confirm-payment")
    expect(page.locator("#receipt")).to_contain_text("Soodustus 20% töötaja")
    expect(page.locator("#kitchen-sent")).to_contain_text("1")
    sale = server.api("/api/v1/sales")[-1]
    assert (sale["total_cents"], sale["payment_method"]) == (599, "cash")
    page.click("#next-customer")
    expect(page.locator("#basket-items .cart-row")).to_have_count(0)
    add(page, "Võileib")
    wait_quote(page)
    expect(page.locator("#subtotal")).to_have_text("4,99 €")
    expect(page.locator("#bill-discount")).to_have_text("Arve soodustus")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.close()


def test_a_counter_sale_by_card_and_the_discount_taken_away(browser, server):
    page = start(browser, server)
    add(page, "Võileib")
    give(page, 10, "REGULAR")                                            # 4,99 - 0,50
    page.click("#card-button")
    expect(page.locator("#bill-total")).to_have_text("4,49 €")
    page.click("#close-modal")
    page.click("#bill-discount")
    page.click("#discount-remove")
    expect(page.locator("#modal")).to_be_hidden()
    wait_quote(page)
    page.click("#card-button")
    expect(page.locator("#bill-total")).to_have_text("4,99 €")
    page.click("#close-modal")
    give(page, 10, "REGULAR")
    page.click("#card-button")
    page.click("#bill-confirm")
    expect(page.locator("#receipt")).to_contain_text("Soodustus 10% püsiklient")
    assert server.api("/api/v1/sales")[-1]["total_cents"] == 449
    page.close()


def test_a_whole_table_bill(browser, server):
    page = start(browser, server)
    page.click('[data-mode="tables"]')
    page.locator(".table-card").first.click()
    add(page, "Võileib")
    add(page, "Kohv")
    wait_quote(page)
    give(page, 50, "COMPLAINT")                                          # 4,99 - 2,50 and 2,50 - 1,25
    expect(page.locator("#subtotal")).to_have_text("3,74 €")
    expect(page.locator("#basket-items .cart-discount")).to_have_count(2)
    shot(page, "table1366")
    page.click("#pay-button")
    page.click("#confirm-payment")
    expect(page.locator("#receipt")).to_contain_text("Soodustus 50% heastamine")
    assert server.api("/api/v1/sales")[-1]["total_cents"] == 374
    page.close()


def test_a_manager_approves_the_counter_sale_as_it_stands(till, auth_server):
    login(till, "Kati", "4829")
    open_drawer(till)

    def ask(pin):
        till.click("#bill-discount")
        till.click('[data-pct="25"]')
        till.click('[data-reason="REGULAR"]')
        till.fill("#approver-pin", pin)
        till.click("#discount-save")
    add(till, "Päevasupp")
    ask("4829")                                                          # her own PIN is no approval
    expect(till.locator("#modal-content")).to_contain_text("juhataja kinnitus ebaõnnestus")
    till.fill("#approver-pin", "7351")
    till.click("#discount-save")
    expect(till.locator("#modal")).to_be_hidden()
    wait_quote(till)
    expect(till.locator("#subtotal")).to_have_text("4,42 €")             # 5,90 - 1,48
    add(till, "Kohv")                                                    # not what the manager looked at
    wait_quote(till)
    expect(till.locator("#subtotal")).to_have_text("8,40 €")
    expect(till.locator("#bill-discount")).to_have_text("Küsi soodustusele uus kinnitus")
    ask("7351")
    expect(till.locator("#modal")).to_be_hidden()
    wait_quote(till)
    till.click("#pay-button")
    till.click("#confirm-payment")
    expect(till.locator("#receipt")).to_contain_text("Soodustus 25% püsiklient")
    expect(till.locator("#receipt")).to_contain_text("6,29")             # 4,42 + 1,87
