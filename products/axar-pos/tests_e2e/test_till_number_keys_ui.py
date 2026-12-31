"""A touch till without a keyboard: every sum asked for at the till can be typed on the screen.

Before: only the free amount and the PIN had number keys. The cash received, the opening float, the counted cash and
a cash movement opened the tablet's own keyboard over the window, and a till without one could not be used at all.
"""

from __future__ import annotations

import os

import pytest
from playwright.sync_api import expect
from test_cashier_ui import add, drawer_action, sales, wait_quote
from test_server_auth import auth_server, login, till  # noqa: F401 (fixtures)

KEYS = "#modal-content .sum-keys"


@pytest.fixture
def touch(browser, server):
    made = []

    def make(width=1024, height=768, has_touch=True):
        ctx = browser.new_context(viewport={"width": width, "height": height}, has_touch=has_touch)
        page = ctx.new_page()
        page.wrong = []
        page.on("pageerror", lambda e: page.wrong.append(str(e)))
        page.goto(f"{server.base}/one/")
        page.wait_for_selector("#product-grid .product")
        made.append(page)
        return page

    yield make
    for page in made:
        assert page.wrong == [], page.wrong
        page.context.close()


def press(page, keys):
    for k in keys:
        page.locator(f'{KEYS} [data-key="{k}"]').tap()


def look(page, name):
    if os.environ.get("SHOTS"):
        page.screenshot(path=f"{os.environ['SHOTS']}/keys-{name}.png")


def open_float(page, keys="50,00"):
    page.click("#open-drawer")
    expect(page.locator(KEYS)).to_be_visible()
    press(page, keys)
    expect(page.locator("#float-input")).to_have_value(keys)
    page.tap("#confirm-open-drawer")
    expect(page.locator("#modal")).to_be_hidden()


def in_window(page):
    """Every key is large enough and wholly in sight, and nothing makes the window scroll sideways."""
    size = page.viewport_size
    for b in page.locator(f"{KEYS} .key").all():
        box = b.bounding_box()
        assert box["width"] >= 48 and box["height"] >= 48, box
        assert box["x"] >= 0 and box["x"] + box["width"] <= size["width"], box
        assert box["y"] >= 0 and box["y"] + box["height"] <= size["height"], box
    assert page.evaluate("(() => { const d = document.querySelector('.dialog'); return d.scrollWidth <= d.clientWidth; })()")


@pytest.mark.parametrize("size", [(1024, 768), (768, 1024), (1366, 768)])
def test_a_day_of_cash_without_a_keyboard(touch, server, size):
    page = touch(*size)
    open_float(page, "20,00")
    add(page, "Kohv")
    wait_quote(page)
    page.tap("#pay-button")
    in_window(page)
    look(page, f"cash-{size[0]}")
    press(page, "10")                                               # over the suggested sum: nobody erases it first
    expect(page.locator("#tender-input")).to_have_value("10")
    expect(page.locator("#change-preview")).to_have_text("7,50 €")
    press(page, ["⌫", "⌫", "5"])
    expect(page.locator("#change-preview")).to_have_text("2,50 €")
    page.tap("#confirm-payment")
    page.wait_for_selector("#modal-content >> text=Tagasi")
    expect(page.locator(KEYS)).to_have_count(0)                     # nothing more to type
    assert [s["tendered_cents"] for s in sales(server)] == [500]
    page.tap("#close-modal")

    drawer_action(page, "menu-close-drawer")
    expect(page.locator("#counted-input")).to_be_visible()
    in_window(page)
    look(page, f"count-{size[0]}")
    press(page, "22,50")
    page.tap("#close-next")
    expect(page.locator("#modal-content")).to_contain_text("vahe 0,00 €")
    expect(page.locator(KEYS)).to_have_count(0)
    page.tap("#confirm-close")
    expect(page.locator("#modal-content")).to_contain_text("Kassa suletud")


def test_the_keys_write_into_the_field_in_use(touch):
    page = touch()
    open_float(page)
    add(page, "Kohv", 2)
    wait_quote(page)
    page.tap("#split-button") if page.locator("#split-button").is_visible() else page.tap("#pay-card")
    amount, given = page.locator("#bill-amount"), page.locator("#bill-tendered")
    expect(amount).to_be_visible()
    page.locator("#method-cash").tap()
    look(page, "bill")
    amount.tap()
    press(page, "2,50")
    expect(amount).to_have_value("2,50")
    expect(given).to_have_value("2,50")
    given.tap()
    press(page, "5")
    expect(amount).to_have_value("2,50")
    expect(given).to_have_value("5")
    expect(page.locator("#bill-change")).to_have_text("2,50 €")
    page.locator("#bill-confirm").tap()
    expect(page.locator("#modal-content")).to_contain_text("2,50")


def test_only_a_sum_can_be_typed(touch):
    page = touch()
    page.click("#open-drawer")
    field = page.locator("#float-input")
    press(page, ",5,,0")
    expect(field).to_have_value("0,50")
    press(page, "⌫" * 6)
    expect(field).to_have_value("")
    press(page, "1" * 14)
    expect(field).to_have_value("1" * 10)
    # In the middle of a sum: at the cursor, as with a keyboard.
    page.evaluate("(() => { const i = document.getElementById('float-input'); i.value = '12,00'; i.setSelectionRange(1, 1); })()")
    press(page, "9")
    expect(field).to_have_value("192,00")
    press(page, "⌫")
    expect(field).to_have_value("12,00")


def test_the_system_keyboard_stays_down_and_a_scan_still_changes_no_sum(touch):
    page = touch()
    open_float(page)
    add(page, "Kohv")
    wait_quote(page)
    page.tap("#pay-button")
    field = page.locator("#tender-input")
    expect(field).to_have_attribute("inputmode", "none")
    press(page, "10")
    page.keyboard.type("4740000000017", delay=0)
    page.keyboard.press("Enter")
    expect(page.locator("#scan-note")).to_contain_text("4740000000017")
    expect(field).to_have_value("10")


def test_a_person_with_a_keyboard_or_a_phone_sees_no_keys(touch):
    for page in (touch(1366, 768, has_touch=False), touch(390, 844)):
        page.click("#open-drawer")
        expect(page.locator("#float-input")).to_have_attribute("inputmode", "decimal")
        expect(page.locator(KEYS)).to_have_count(0)


def test_the_free_amount_keeps_its_own_keys(touch, server):
    page = touch()
    open_float(page)
    page.locator("#product-grid .product", has_text="Vaba summa").first.tap()
    expect(page.locator("#modal-content .keypad")).to_have_count(1)


def test_who_enters_the_pin_on_the_screen_gets_the_keys_everywhere(till):  # noqa: F811
    """The computer says that it has no touch screen; how the person signed in says otherwise."""
    login(till, "Kati", "4829")
    till.click("#open-drawer")
    expect(till.locator(KEYS)).to_be_visible()
    till.click("#close-modal")
    till.click("#lock-button")
    expect(till.locator("#pin-input")).to_be_visible()
    till.click("#pin-input")
    till.keyboard.type("4829")
    till.keyboard.press("Enter")
    expect(till.locator("#auth-screen")).to_be_hidden()
    till.click("#open-drawer")
    expect(till.locator("#float-input")).to_be_visible()
    expect(till.locator(KEYS)).to_have_count(0)
