"""Owner 27.12: the cashier types a table number or a stand number in quick sale; the receipt and the kitchen show it.
And: small product buttons, so more of the menu is on the screen."""

import pytest
from playwright.sync_api import expect

from conftest import Server
from test_cashier_ui import add, no_horizontal_scroll, open_drawer, pay, wait_quote


@pytest.fixture(scope="module")
def srv(tmp_path_factory):
    s = Server(tmp_path_factory.mktemp("marker"))
    yield s
    s.stop()


def till(browser, srv, w=1180, h=820, touch=True):
    p = browser.new_context(viewport={"width": w, "height": h}, has_touch=touch).new_page()
    p.goto(f"{srv.base}/one/")
    p.wait_for_selector("#product-grid .product")
    if p.locator("#open-drawer").is_visible():
        open_drawer(p)
    return p


def keys(p, text):
    for k in text:
        p.locator(".keypad").get_by_role("button", name=k, exact=True).click()


def test_the_number_goes_from_the_keypad_to_the_receipt_and_the_kitchen(browser, srv):
    p = till(browser, srv)
    mark = p.locator("#marker-button")
    mark.click()
    keys(p, "12")
    p.click("#marker-save")
    expect(mark).to_have_text("12")
    p.reload()                                                       # kept, also before the first product
    p.wait_for_selector("#product-grid .product")
    expect(mark).to_have_text("12")
    add(p, "Päevasupp")
    pay(p, "10")
    expect(p.locator("#receipt")).to_contain_text("Laud / tunnus 12")
    p.click("#next-customer")
    expect(mark).to_have_text("Laud / tunnus")                       # the next customer has no number
    p.click('[data-mode="kitchen"]')
    expect(p.locator(".ticket-head", has_text="Laud / tunnus 12")).to_be_visible()
    p.context.close()


def test_letters_a_change_and_taking_it_off(browser, srv):
    p = till(browser, srv, touch=False)
    mark = p.locator("#marker-button")
    mark.click()
    p.keyboard.type("A7")                                            # with a keyboard the field is ready at once
    p.keyboard.press("Enter")
    expect(mark).to_have_text("A7")
    mark.click()
    keys(p, "31")                                                    # the first key replaces the old number
    expect(p.locator("#marker-input")).to_have_value("31")
    p.click("#marker-save")
    expect(mark).to_have_text("31")
    mark.click()
    p.click("#marker-remove")
    expect(mark).to_have_text("Laud / tunnus")
    p.click('[data-mode="tables"]')
    expect(mark).to_be_hidden()                                      # a table bill has its table
    p.context.close()


def test_a_card_sale_has_it_too(browser, srv):
    p = till(browser, srv)
    p.click("#marker-button")
    keys(p, "45")
    p.click("#marker-save")
    add(p, "Kohv")
    wait_quote(p)
    p.click("#card-button")
    p.click("#bill-confirm")
    expect(p.locator("#receipt, #bill-receipt").first).to_contain_text("Laud / tunnus 45")
    p.keyboard.press("Escape")
    expect(p.locator("#marker-button")).to_have_text("Laud / tunnus")
    assert "45" in [s["marker"] for s in srv.api("/api/v1/sales")]
    p.context.close()


@pytest.mark.parametrize("w,h,across", [(1180, 820, 5), (1024, 768, 4), (1920, 1080, 9), (390, 844, 2)])
def test_more_products_fit_and_every_button_is_easy_to_hit(browser, srv, w, h, across):
    p = till(browser, srv, w, h)
    no_horizontal_scroll(p)
    tiles = p.eval_on_selector_all("#product-grid .product", """(xs) => xs.map((x) => { const r = x.getBoundingClientRect();
      return { top: Math.round(r.top), w: r.width, h: r.height, cut: x.scrollWidth > x.clientWidth || x.scrollHeight > x.clientHeight + 1 }; })""")
    assert sum(t["top"] == tiles[0]["top"] for t in tiles) >= across, tiles
    assert all(t["w"] >= 120 and 72 <= t["h"] <= 100 and not t["cut"] for t in tiles), tiles
    assert p.eval_on_selector("#marker-button", "(b) => b.scrollWidth <= b.clientWidth && b.getBoundingClientRect().height >= 48")
    p.context.close()
