"""A discount for one line of a counter sale (owner 30.12): the dialog asks what it is for, each line keeps its own, and
the receipt, the reload, the parked basket and the manager's word follow it. Demo: Võileib 4,99, Kohv 2,50."""

import os

import pytest
from playwright.sync_api import expect
from test_bill_discount_ui import start
from test_cashier_ui import add, open_drawer, wait_quote
from test_server_auth import auth_server, login, till  # noqa: F401  (fixtures)

SHOTS = os.environ.get("SHOTS")


def target(p, name):
    p.locator(".discount-for button", has_text=name).click()
    expect(p.locator(".discount-for button", has_text=name)).to_have_attribute("aria-pressed", "true")


def give(p, name, pct, reason="STAFF"):
    p.click("#bill-discount")
    target(p, name)
    p.click(f'[data-pct="{pct}"]'); p.click(f'[data-reason="{reason}"]')
    p.click("#discount-save")
    expect(p.locator("#modal")).to_be_hidden()
    wait_quote(p)


def off(p, name):
    return p.locator("#basket-items .cart-row", has_text=name).locator(".cart-discount")


@pytest.mark.parametrize("size", [(390, 844), (1366, 768)])
def test_each_line_its_own(browser, server, size):
    p = start(browser, server, size)
    add(p, "Võileib"); add(p, "Kohv"); wait_quote(p)
    p.click("#bill-discount")
    expect(p.locator(".discount-for button")).to_have_count(3)
    target(p, "Kohv")
    if SHOTS:
        p.screenshot(path=f"{SHOTS}/line_off_{size[0]}.png")
    for b in p.locator(".discount-for button").all():
        assert b.bounding_box()["height"] >= 48
    p.click("#close-modal")
    give(p, "Kohv", 50, "COMPLAINT")                                       # 2,50 - 1,25
    expect(off(p, "Kohv")).to_have_text("Soodustus −50 % · heastamine")
    expect(off(p, "Võileib")).to_have_count(0)
    expect(p.locator("#subtotal")).to_have_text("6,24 €")
    give(p, "Võileib", 10)                                                 # 4,99 - 0,50
    expect(p.locator("#subtotal")).to_have_text("5,74 €")
    p.reload(); wait_quote(p)
    expect(p.locator("#subtotal")).to_have_text("5,74 €")
    expect(off(p, "Kohv")).to_contain_text("50 %")
    p.evaluate("document.querySelector('#pay-button').click()")
    expect(p.locator("#payment-due")).to_have_text("5,75 €")
    p.click("#confirm-payment")
    expect(p.locator("#receipt")).to_contain_text("Soodustus 50% heastamine")
    expect(p.locator("#receipt")).to_contain_text("Soodustus 10% töötaja")
    sale = server.api("/api/v1/sales")[-1]
    assert sale["total_cents"] == 574
    p.click("#next-customer")
    add(p, "Kohv"); wait_quote(p)
    expect(p.locator("#subtotal")).to_have_text("2,50 €")                  # the next customer starts without
    p.close()


def test_the_whole_sale_and_one_line_apart(browser, server):
    p = start(browser, server)
    add(p, "Võileib"); add(p, "Kohv"); wait_quote(p)
    give(p, "Kogu müük", 10)                                               # 4,49 + 2,25
    expect(p.locator("#subtotal")).to_have_text("6,74 €")
    give(p, "Kohv", 20)                                                    # 4,49 + 2,00
    expect(p.locator("#subtotal")).to_have_text("6,49 €")
    p.click("#bill-discount"); target(p, "Kohv"); p.click("#discount-remove")
    wait_quote(p)                                                          # this one goes without: 4,49 + 2,50
    expect(p.locator("#subtotal")).to_have_text("6,99 €")
    add(p, "Mineraalvesi 0,5 l"); wait_quote(p)                                  # a later one has the sale's: 1,80 - 0,18
    expect(p.locator("#subtotal")).to_have_text("8,61 €")
    p.click("#card-button")
    expect(p.locator("#bill-total")).to_have_text("8,61 €")                # the bill says what the screen said
    p.click("#close-modal")
    p.click("#bill-discount"); p.click("#discount-remove")
    wait_quote(p)
    expect(p.locator("#subtotal")).to_have_text("9,29 €")
    expect(p.locator(".cart-discount")).to_have_count(0)
    p.click("#card-button")
    expect(p.locator("#bill-total")).to_have_text("9,29 €")
    p.close()


def test_a_parked_sale_keeps_its_discounts(browser, server):
    p = start(browser, server)
    add(p, "Võileib"); add(p, "Kohv"); wait_quote(p)
    give(p, "Kohv", 50)
    p.click("#park-button")
    expect(p.locator("#basket-items .cart-row")).to_have_count(0)
    add(p, "Kohv"); wait_quote(p)
    expect(p.locator("#subtotal")).to_have_text("2,50 €")
    p.click("#pay-button"); p.click("#confirm-payment"); p.click("#next-customer")
    p.click("#parked-button")
    wait_quote(p)
    expect(p.locator("#subtotal")).to_have_text("6,24 €")
    p.click("#card-button")
    expect(p.locator("#bill-total")).to_have_text("6,24 €")
    p.close()


def test_two_lines_of_one_product_are_told_apart(browser, server):
    p = start(browser, server)
    add(p, "Võileib"); add(p, "Võileib"); wait_quote(p)
    p.locator("[data-note]").first.click()
    p.fill("#note-input", "ilma sibulata")
    p.click("#note-one")
    expect(p.locator("#basket-items .cart-row")).to_have_count(2)
    give(p, "ilma sibulata", 100, "COMPLAINT")
    expect(p.locator("#subtotal")).to_have_text("4,99 €")
    p.click("#card-button")
    expect(p.locator("#bill-total")).to_have_text("4,99 €")
    p.click("#bill-confirm")
    expect(p.locator("#receipt")).to_contain_text("Soodustus 100% heastamine")
    p.close()


def test_a_managers_word_for_a_line_is_for_the_sale_as_it_stood(till, auth_server):
    login(till, "Kati", "4829")
    open_drawer(till)
    add(till, "Päevasupp"); add(till, "Kohv"); wait_quote(till)

    def ask():
        till.click("#bill-discount"); target(till, "Päevasupp")
        till.click('[data-pct="50"]'); till.click('[data-reason="COMPLAINT"]')
        till.fill("#approver-pin", "7351"); till.click("#discount-save")
        expect(till.locator("#modal")).to_be_hidden()
        wait_quote(till)
    ask()
    expect(till.locator("#subtotal")).to_have_text("5,45 €")               # 2,95 + 2,50
    till.click("#bill-discount"); target(till, "Kohv")                     # a small one of her own needs no second word
    till.click('[data-pct="10"]'); till.click('[data-reason="STAFF"]'); till.click("#discount-save")
    expect(till.locator("#modal")).to_be_hidden(); wait_quote(till)
    expect(till.locator("#subtotal")).to_have_text("5,20 €")
    till.reload(); wait_quote(till)
    till.click("#card-button")
    expect(till.locator("#bill-total")).to_have_text("5,20 €")             # still approved after a reload
    till.click("#close-modal")
    add(till, "Kohv"); wait_quote(till)                                    # the sale changed: only her own stays
    expect(till.locator("#subtotal")).to_have_text("10,40 €")              # 5,90 + 5,00 - 0,50
    expect(till.locator("#bill-discount")).to_have_text("Küsi soodustusele uus kinnitus")
    till.click("#card-button")
    expect(till.locator("#bill-total")).to_have_text("10,40 €")
