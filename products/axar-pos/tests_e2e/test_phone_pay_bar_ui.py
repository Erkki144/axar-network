"""On a phone one payment row is on the screen, not two: the bar at the bottom goes when the real buttons are seen."""

import pytest
from playwright.sync_api import expect

from test_cashier_ui import add, open_drawer, wait_quote

REAL = ("#pay-button", "#card-button", "#split-button", "#bill-discount")
HIT = """(s) => { const e = document.querySelector(s), r = e.getBoundingClientRect();
  return [r.top + 4, r.bottom - 4].every((y) => { const h = document.elementFromPoint(r.x + r.width / 2, y); return h === e || e.contains(h); }); }"""


@pytest.fixture(params=[(390, 844), (360, 640)], ids=lambda s: f"{s[0]}x{s[1]}")
def small(request, browser, server):
    ctx = browser.new_context(viewport={"width": request.param[0], "height": request.param[1]}, has_touch=True)
    p = ctx.new_page()
    p.goto(f"{server.base}/one/")
    p.wait_for_selector("#product-grid .product")
    open_drawer(p)
    yield p
    ctx.close()


def test_the_bar_goes_when_the_real_buttons_are_seen_and_comes_back(small):
    bar = small.locator("#mini-cart")
    add(small, "Kohv"); add(small, "Latte"); wait_quote(small)
    expect(bar).to_be_visible()                                          # among the products the payment is always at hand
    assert small.evaluate("document.querySelector('#mini-count').getClientRects()[0].height") < 24    # "2 toodet" on one row
    small.evaluate("scrollTo(0, document.documentElement.scrollHeight)")
    expect(bar).to_be_hidden()
    assert [s for s in REAL if not small.evaluate(HIT, s)] == []         # nothing lies over any of them
    small.evaluate("scrollTo(0, 0)")
    expect(bar).to_be_visible()
    small.locator("#mini-pay").tap()
    expect(small.locator("#payment-due")).to_have_text("6,30 €")
    small.keyboard.press("Escape")
    small.locator("#mini-card").tap()                                    # closing a window leaves the bar working
    expect(small.locator("#bill-confirm")).to_be_visible()


def test_the_keyboard_is_not_left_on_a_bar_that_went(small):
    add(small, "Kohv"); wait_quote(small)
    small.locator("#mini-view").focus()
    small.evaluate("scrollTo(0, document.documentElement.scrollHeight)")
    expect(small.locator("#mini-cart")).to_be_hidden()
    expect(small.locator("#pay-button")).to_be_focused()


def test_the_bar_is_not_taken_from_under_a_finger(small):
    """The page still glides when the finger comes down: the bar stays until it is lifted, and the press counts."""
    add(small, "Kohv"); wait_quote(small)
    box = small.locator("#mini-pay").bounding_box()
    small.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    small.mouse.down()
    small.evaluate("scrollTo(0, document.documentElement.scrollHeight)")
    small.wait_for_timeout(400)
    expect(small.locator("#mini-cart")).to_be_visible()
    small.mouse.up()
    expect(small.locator("#payment-due")).to_have_text("2,50 €")


def test_turning_the_phone_moves_the_line(browser, server):
    p = browser.new_context(viewport={"width": 390, "height": 844}).new_page()
    p.goto(f"{server.base}/one/")
    p.wait_for_selector("#product-grid .product")
    open_drawer(p); add(p, "Kohv"); wait_quote(p)
    p.evaluate("scrollTo(0, document.documentElement.scrollHeight)")
    expect(p.locator("#mini-cart")).to_be_hidden()
    p.set_viewport_size({"width": 390, "height": 420}); p.evaluate("scrollTo(0, 0)")
    expect(p.locator("#mini-cart")).to_be_visible()
    p.set_viewport_size({"width": 1024, "height": 768})
    expect(p.locator("#mini-cart")).to_be_hidden()
    expect(p.locator("#pay-button")).to_be_visible()
