"""At the counter each client pays for their own things (owner 30.12): choose items, they become a bill of their own, what
is left waits for the next one, until everything is paid. Kohv 2,50, Päevasupp 5,90, Võileib 4,99."""

import os

import pytest
from playwright.sync_api import expect
from test_bill_discount_ui import give, start
from test_cashier_ui import add, open_drawer, sales, wait_quote
from test_extras_ui import fits

SHOTS = os.environ.get("SHOTS")


def shot(p, name):
    if SHOTS:
        p.screenshot(path=f"{SHOTS}/{name}.png")


def share(p):
    wait_quote(p)
    p.evaluate("document.querySelector('#split-button').click()")
    p.click('[data-how="items"]')


def pick(p, *names):
    for name in names:
        p.locator("#split-pick .pick", has_text=name).click()


def totals(server):
    return sorted(x["total_cents"] for x in sales(server))


@pytest.mark.parametrize("size", [(390, 844), (1366, 768)])
def test_until_every_item_is_paid_by_somebody(browser, server, size):
    p = start(browser, server, size)
    add(p, "Päevasupp", 2)
    add(p, "Kohv")
    add(p, "Võileib")                                                       # 19,29
    wait_quote(p)
    for row in p.locator(".cart-row").all():                                # the sum of a long name stands beside its buttons
        plus, price = row.locator(".qty-btn").last.bounding_box(), row.locator(".cart-price").bounding_box()
        assert plus["x"] + plus["width"] <= price["x"], (plus, price)
        assert row.locator(".cart-name").bounding_box()["height"] < 24, row.inner_text()
    share(p)
    expect(p.locator("#split-pick li")).to_have_count(3)
    hero = p.locator("#bill-remaining").bounding_box()
    assert hero["height"] < 60, hero                                        # „19,29 €“ on one line
    pick(p, "Päevasupp", "Kohv")
    expect(p.locator("#pick-part")).to_have_text("8,40 €")
    expect(p.locator("#pick-left")).to_have_text("10,89 €")
    fits(p)
    shot(p, f"counter-items{size[0]}")
    p.locator("#split-pay").dblclick()                                      # a double press cuts it once
    expect(p.locator("#bill-total")).to_have_text("8,40 €")
    p.click("#method-card")
    p.click("#bill-confirm")
    expect(p.locator("#receipt")).to_contain_text("8,40")
    expect(p.locator("#next-customer")).to_have_text("Järgmine maksja")
    p.click("#next-customer")                                               # the rest is asked the same way
    expect(p.locator("#split-pick li")).to_have_count(2)
    pick(p, "Võileib")
    expect(p.locator("#pick-left")).to_have_text("5,90 €")
    shot(p, f"counter-items-next{size[0]}")
    p.click("#split-pay")
    expect(p.locator("#bill-total")).to_have_text("4,99 €")
    p.click("#bill-confirm")                                                # in cash 5,00
    expect(p.locator("#receipt")).to_contain_text("4,99")
    p.click("#next-customer")                                               # one is left: straight to its payment
    expect(p.locator("#bill-total")).to_have_text("5,90 €")
    p.click("#method-card")
    p.click("#bill-confirm")
    expect(p.locator("#next-customer")).to_have_text("Järgmine klient")
    p.click("#next-customer")
    expect(p.locator("#park-button")).to_be_hidden()                        # the basket is empty, nothing waits
    expect(p.locator("#parked-button")).to_be_hidden()
    assert totals(server) == [499, 590, 840]


def test_a_client_who_changes_their_mind_gets_one_basket_back(phone, server):
    open_drawer(phone)
    add(phone, "Kohv", 2)
    add(phone, "Päevasupp")                                                 # 10,90
    share(phone)
    pick(phone, "Kohv")
    phone.click("#split-pay")
    expect(phone.locator("#bill-total")).to_have_text("2,50 €")
    phone.click("#method-card")
    phone.select_option("#bill-simulate", "declined")
    phone.click("#bill-confirm")
    expect(phone.locator("#modal")).to_contain_text("kaart keeldus")
    phone.click("#close-modal")
    wait_quote(phone)
    expect(phone.locator("#subtotal")).to_have_text("10,90 €")
    expect(phone.locator("#parked-button")).to_be_hidden()
    share(phone)                                                            # and it can be shared again
    expect(phone.locator("#split-pick li")).to_have_count(2)
    pick(phone, "Päevasupp", "Kohv", "Kohv")
    expect(phone.locator("#split-pay")).to_be_disabled()                    # everything chosen is no sharing
    phone.click("#close-modal")
    assert sales(server) == []


def test_a_reload_between_the_payers_loses_nothing(phone, server):
    open_drawer(phone)
    add(phone, "Kohv")
    add(phone, "Päevasupp")
    share(phone)
    pick(phone, "Kohv")
    phone.click("#split-pay")
    expect(phone.locator("#bill-total")).to_have_text("2,50 €")
    phone.reload()                                                          # the part is on the screen, the rest under „Ootel“
    wait_quote(phone)
    expect(phone.locator("#subtotal")).to_have_text("2,50 €")
    expect(phone.locator("#parked-button")).to_contain_text("1")
    phone.evaluate("document.querySelector('#card-button').click()")
    phone.click("#bill-confirm")
    phone.click("#next-customer")
    phone.evaluate("document.querySelector('#parked-button').click()")
    wait_quote(phone)
    expect(phone.locator("#subtotal")).to_have_text("5,90 €")
    assert totals(server) == [250]


def test_a_part_paid_in_cash_and_card_keeps_the_rest_waiting(phone, server):
    open_drawer(phone)
    add(phone, "Kohv")
    add(phone, "Päevasupp")
    share(phone)
    pick(phone, "Päevasupp")
    phone.click("#split-pay")
    phone.fill("#bill-tendered", "2")
    phone.click("#cash-then-card")
    expect(phone.locator("#bill-remaining")).to_have_text("3,90 €")
    phone.click("#close-modal")                                             # money is taken: this bill has to be finished first
    expect(phone.locator("#parked-button")).to_contain_text("1")
    phone.evaluate("document.querySelector('#split-button').click()")
    expect(phone.locator("#bill-remaining")).to_have_text("3,90 €")
    phone.click("#method-card")
    phone.click("#bill-confirm")
    expect(phone.locator("#next-customer")).to_have_text("Järgmine maksja")
    phone.click("#next-customer")
    expect(phone.locator("#bill-total")).to_have_text("2,50 €")
    assert totals(server) == [590]


def test_a_discount_goes_with_every_item(browser, server):
    p = start(browser, server, (1366, 768))
    add(p, "Kohv", 2)
    add(p, "Päevasupp")
    wait_quote(p)
    give(p, 10)                                                             # 4,50 + 5,31 = 9,81
    share(p)
    pick(p, "Päevasupp")
    expect(p.locator("#pick-part")).to_have_text("5,31 €")
    expect(p.locator("#pick-left")).to_have_text("4,50 €")
    p.click("#split-pay")
    expect(p.locator("#bill-total")).to_have_text("5,31 €")
    p.click("#method-card")
    p.click("#bill-confirm")
    p.click("#next-customer")
    expect(p.locator("#bill-total")).to_have_text("4,50 €")
    expect(p.locator("#bill-discount")).to_contain_text("−10 %")
    p.click("#close-modal")
    assert totals(server) == [531]
