"""K9 (owner 29.12, inventory of the till): the next guest is served while the first looks for the wallet."""
import pytest
from playwright.sync_api import expect

from conftest import _page
from test_cashier_ui import add, open_drawer, wait_quote


@pytest.fixture
def till(browser, server):
    made = []

    def at(w=1280, h=800):
        p = _page(browser, server, w, h)
        made.append(p)
        if p.locator("#open-drawer").is_visible():
            open_drawer(p)
        return p
    yield at
    for p in made:
        assert p.errors == []
        p.context.close()


def pay_cash(p):
    wait_quote(p)
    p.click("#pay-button")
    p.click("#confirm-payment")
    p.wait_for_selector("#modal .state-ok, #modal .receipt, #new-sale", timeout=10_000)
    p.keyboard.press("Escape")


def test_two_guests_change_places_and_nothing_is_lost(till):
    p = till()
    expect(p.locator("#park-button")).to_be_hidden()
    add(p, "Kohv")
    add(p, "Kohv")
    p.click("#dine-away")
    p.click("#park-button")
    expect(p.locator("#basket-count")).to_have_text("0")
    expect(p.locator("#dine-here")).to_have_attribute("aria-pressed", "true")       # the next guest starts afresh
    expect(p.locator("#parked-button")).to_have_text("1 ootel")
    add(p, "Latte")
    p.reload()                                                                      # both are still there
    expect(p.locator("#basket-items .cart-name")).to_have_text(["Latte"])
    p.click("#parked-button")
    expect(p.locator(".parked-open")).to_contain_text("2 tk · kaasa")
    expect(p.locator(".parked-open")).to_contain_text("2 × Kohv")
    p.click(".parked-open")                                                         # they change places in one press
    expect(p.locator("#basket-items .cart-name")).to_have_text(["Kohv"])
    expect(p.locator("#basket-count")).to_have_text("2")
    expect(p.locator("#dine-away")).to_have_attribute("aria-pressed", "true")
    expect(p.locator("#parked-button")).to_have_text("1 ootel")
    pay_cash(p)
    expect(p.locator("#basket-count")).to_have_text("0")
    p.click("#parked-button")                                                       # only one waits and nothing is on: no question
    expect(p.locator("#basket-items .cart-name")).to_have_text(["Latte"])
    expect(p.locator("#parked-button")).to_be_hidden()
    pay_cash(p)


def test_a_nervous_double_press_parks_once_and_a_wrong_one_is_deleted_on_the_second_press(till):
    p = till(390, 844)
    add(p, "Kohv")
    p.locator("#park-button").scroll_into_view_if_needed()
    p.locator("#park-button").dblclick()
    expect(p.locator("#parked-button")).to_have_text("1 ootel")
    add(p, "Latte")
    p.locator("#park-button").scroll_into_view_if_needed()
    p.click("#park-button")
    expect(p.locator("#parked-button")).to_have_text("2 ootel")
    p.click("#parked-button")
    drop = p.locator(".parked-row", has_text="Kohv").locator(".text-btn")
    drop.click()
    expect(p.locator(".parked-row")).to_have_count(2)
    drop.click()
    expect(p.locator(".parked-row")).to_have_count(1)
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    p.click(".parked-open")
    expect(p.locator("#basket-items .cart-name")).to_have_text(["Latte"])


def test_a_partly_paid_sale_stays_and_the_reason_is_said(till):
    p = till()
    add(p, "Kohv")
    wait_quote(p)
    p.click("#split-button")
    expect(p.locator("#modal")).to_contain_text("Arve kokku 2,50 €")
    p.keyboard.press("Escape")
    p.route("**/api/v1/orders/*", lambda r: r.fulfill(status=200, content_type="application/json", body='{"status":"partially_paid"}')
            if r.request.method == "GET" else r.continue_())
    p.click("#park-button")
    expect(p.locator("#sold-out-note")).to_contain_text("Osa sellest arvest on makstud")
    expect(p.locator("#basket-count")).to_have_text("1")
    p.unroute("**/api/v1/orders/*")
    p.route("**/api/v1/orders/*", lambda r: r.abort())
    p.click("#park-button")
    expect(p.locator("#sold-out-note")).to_contain_text("Server ei vastanud")
    expect(p.locator("#basket-count")).to_have_text("1")
    p.unroute("**/api/v1/orders/*")
    p.click("#park-button")
    expect(p.locator("#parked-button")).to_have_text("1 ootel")
    add(p, "Latte")                                                                  # the hidden bill of this till is written anew
    wait_quote(p)
    p.click("#split-button")
    expect(p.locator("#modal")).to_contain_text("Arve kokku 3,80 €")


def test_closing_the_shift_says_who_is_still_waiting(till):
    p = till()
    add(p, "Kohv")
    p.click("#park-button")
    p.click("#drawer-status button")
    close = p.locator("#menu-close-drawer, #close-drawer").first
    close.click()
    expect(p.locator("#modal")).to_contain_text("Ootel on veel 1 maksmata tellimus.")
