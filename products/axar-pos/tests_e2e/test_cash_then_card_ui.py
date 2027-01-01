"""Less cash than the bill (owner 30.12): the client gives 5 € of 8,65 €. One press takes the cash, the next one sends the
rest to the terminal; one sale, one receipt. Kohv 2,50, Võileib 4,99, Päevasupp 5,90."""

import os

import pytest
from playwright.sync_api import expect
from test_bill_discount_ui import start
from test_bill_payments_ui import table_with
from test_cashier_ui import add, open_drawer, sales, wait_quote
from test_extras_ui import fits

SHOTS = os.environ.get("SHOTS")
REST = "#cash-then-card"


def shot(p, name):
    if SHOTS:
        p.screenshot(path=f"{SHOTS}/{name}.png")


def cash(p, text):
    wait_quote(p)
    p.evaluate("document.querySelector('#pay-button').click()")
    p.fill("#tender-input", text)


def paid(server):
    """The only sale: its total and what of it came in cash."""
    [s] = sales(server)
    return s["total_cents"], s["cash_due_cents"], s["payment_method"]


@pytest.mark.parametrize("size", [(390, 844), (1366, 768)])
def test_the_cash_there_is_and_the_rest_by_card(browser, server, size):
    p = start(browser, server, size)
    add(p, "Võileib")
    add(p, "Kohv", 2)                                                       # 9,99, in cash 10,00
    cash(p, "5")
    expect(p.locator(REST)).to_have_text("Võta 5,00 € sularahasülejäänud 4,99 € kaardiga")
    expect(p.locator("#confirm-payment")).to_have_count(0)
    fits(p)
    shot(p, f"cash-then-card{size[0]}")
    p.locator(REST).dblclick()                                              # a double press takes the cash once
    expect(p.locator("#bill-paid")).to_have_text("5,00 €")
    expect(p.locator("#bill-remaining")).to_have_text("4,99 €")
    expect(p.locator("#method-card")).to_have_attribute("aria-pressed", "true")
    expect(p.locator("#bill-confirm")).to_have_text("Saada terminali 4,99 €")
    assert sales(server) == []
    shot(p, f"rest{size[0]}")
    p.click("#bill-confirm")
    expect(p.locator("#receipt")).to_contain_text("9,99")
    assert paid(server) == (999, 500, "mixed")


def test_the_offer_follows_what_is_typed(phone, server):
    open_drawer(phone)
    add(phone, "Päevasupp")
    cash(phone, "1,00")
    expect(phone.locator("#payment-error")).to_have_text("Sularahast ei piisa.")
    expect(phone.locator(REST)).to_contain_text("ülejäänud 4,90 € kaardiga")
    phone.fill("#tender-input", "10")                                       # enough after all
    expect(phone.locator(REST)).to_have_count(0)
    expect(phone.locator("#confirm-payment")).to_be_enabled()
    for text in ("0", "", "abc"):
        phone.fill("#tender-input", text)
        expect(phone.locator(REST)).to_have_count(0)
        expect(phone.locator("#confirm-payment")).to_be_disabled()
    assert sales(server) == []


def test_any_amount_is_typed_to_the_cent(phone, server):
    """Owner 30.12: "sularahamakset peaks ise saama sisestada, meil sendid ka kasutuses"."""
    open_drawer(phone)
    add(phone, "Võileib")
    add(phone, "Kohv")                                                      # 7,49, in cash 7,50
    wait_quote(phone)
    phone.evaluate("document.querySelector('#pay-button').click()")
    expect(phone.locator("#tender-input")).to_be_focused()
    phone.keyboard.type("7,49")                                             # over the suggested sum, nothing to erase first
    expect(phone.locator("#tender-input")).to_have_value("7,49")
    expect(phone.locator("#payment-error")).to_have_text("Sularahas ümardatakse 5 sendini: vaja 7,50 €.")
    expect(phone.locator(REST)).to_have_count(0)
    phone.click("#tender-input")
    phone.fill("#tender-input", "5,37")
    expect(phone.locator(REST)).to_contain_text("ülejäänud 2,12 € kaardiga")
    phone.click(REST)
    expect(phone.locator("#bill-remaining")).to_have_text("2,12 €")
    phone.click("#method-cash")                                             # the rest in cash after all: 7,50 in all, not 7,47 or 7,52
    expect(phone.locator("#bill-confirm")).to_have_text("Võta sularaha 2,13 €")
    phone.click("#bill-amount")
    phone.keyboard.type("1,01")                                             # another odd part
    expect(phone.locator("#bill-confirm")).to_have_text("Võta sularaha 1,01 €tasuda jääb 1,11 €")
    phone.click("#bill-confirm")
    expect(phone.locator("#bill-remaining")).to_have_text("1,11 €")
    phone.click("#method-card")
    phone.click("#bill-confirm")
    expect(phone.locator("#receipt")).to_contain_text("7,49")
    assert paid(server) == (749, 638, "mixed")


def test_a_table_and_a_declined_card_leave_the_rest_to_pay(phone, server):
    open_drawer(phone)
    table_with(phone, "Laud 01", "Kohv", 2)
    cash(phone, "2")
    phone.click(REST)
    expect(phone.locator("#bill-remaining")).to_have_text("3,00 €")
    phone.select_option("#bill-simulate", "declined")
    phone.click("#bill-confirm")
    expect(phone.locator("#modal")).to_contain_text("kaart keeldus")
    expect(phone.locator("#bill-paid")).to_have_text("2,00 €")              # the cash is not asked for again
    phone.click("#method-cash")
    phone.fill("#bill-tendered", "1")                                       # and again too little: the same way out
    expect(phone.locator(REST)).to_contain_text("ülejäänud 2,00 € kaardiga")
    phone.click(REST)
    expect(phone.locator("#bill-remaining")).to_have_text("2,00 €")
    phone.select_option("#bill-simulate", "approved")
    phone.click("#bill-confirm")
    expect(phone.locator("#receipt")).to_contain_text("5,00")
    assert paid(server) == (500, 300, "mixed")


def test_with_a_discount_the_rest_is_what_the_server_says(browser, server):
    """The owner's own case: the bill has a discount for staff."""
    p = start(browser, server, (1366, 768))
    add(p, "Kohv", 2)
    add(p, "Võileib")
    wait_quote(p)
    p.click("#bill-discount")
    p.click('[data-pct="10"]')
    p.click('[data-reason="STAFF"]')
    p.click("#discount-save")
    expect(p.locator("#bill-discount")).to_contain_text("−10 %")
    cash(p, "5")                                                            # 9,99 − 1,00 = 8,99
    expect(p.locator(REST)).to_contain_text("ülejäänud 3,99 € kaardiga")
    p.click(REST)
    expect(p.locator("#bill-remaining")).to_have_text("3,99 €")
    p.click("#bill-confirm")
    expect(p.locator("#receipt")).to_contain_text("8,99")
    assert paid(server) == (899, 500, "mixed")


def test_a_lost_answer_does_not_take_the_cash_twice(phone, server):
    open_drawer(phone)
    add(phone, "Kohv", 2)
    cash(phone, "2")
    lost = []

    def drop(route):
        if not lost:
            lost.append(1)
            route.fetch()
            route.abort()
        else:
            route.continue_()
    phone.route("**/payments", drop)
    phone.click(REST)
    expect(phone.locator("#bill-confirm")).to_have_text("Proovi uuesti (sama makse)")
    phone.click("#bill-confirm")
    expect(phone.locator("#bill-paid")).to_have_text("2,00 €")
    expect(phone.locator("#bill-remaining")).to_have_text("3,00 €")
    phone.click("#bill-confirm")
    expect(phone.locator("#receipt")).to_contain_text("5,00")
    assert paid(server) == (500, 200, "mixed")
