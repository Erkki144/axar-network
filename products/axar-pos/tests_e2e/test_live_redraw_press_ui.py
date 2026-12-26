"""F69: a live stock redraw (somebody else sells or receives goods) must not swallow what a person is doing.

CI lost a press on "Lisa pakend" once: the redraw took the button out of the page between the press and the
release, so the browser sent no click and nothing happened, not even an error. Here the redraw is held and
let go exactly in the middle of the press, so the fault appears every time instead of once in many runs.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_item_packs_ui import new_invoice, other_delivery, save_and_post

HOLD = """(pattern) => { const f = window.fetch; window.held = 0; const re = new RegExp(pattern);
    const gate = new Promise((r) => { window.letGo = r; });
    window.fetch = async (u, o) => { const a = await f(u, o);
        if (re.test(String(u))) { window.held += 1; await gate; } return a; }; }"""


@pytest.fixture
def stock(page):  # noqa: F811
    """The stock list with 5 kg of potatoes from Talu OÜ."""
    p = page
    open_inventory(p)
    new_invoice(p, "A-4001")
    p.select_option("#inv-supplier", "new")
    p.fill("#inv-new-supplier", "Talu OÜ")
    line = p.locator(".inv-line").first
    line.locator(".inv-item").select_option("new")
    line.locator(".inv-new-item").fill("Kartul")
    line.locator(".inv-qty").fill("5")
    line.locator(".inv-net").fill("10,00")
    save_and_post(p, "A-4001")
    p.locator('[data-tab="stock"]').click()
    expect(p.locator("tr[data-item]:has(td:text-is('Kartul'))")).to_contain_text("5 kg")
    return p


def open_card(p):
    p.locator("tr[data-item]:has(td:text-is('Kartul')) button").click()
    p.locator("#inv-packs summary").click()
    expect(p.locator("#pack-add")).to_be_visible()


def redraw_under_way(p, pattern):
    p.evaluate(HOLD, pattern)
    other_delivery(p.srv)
    p.wait_for_function("window.held > 0")


def press_across_the_redraw(p, target):
    """Button down, the redraw gets its data and all the time it needs, button up."""
    target.scroll_into_view_if_needed()
    box = target.bounding_box()
    p.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    p.mouse.down()
    p.evaluate("window.letGo()")
    p.wait_for_timeout(500)
    p.mouse.up()


CARD = r"/items/\d+/card"


def test_a_press_on_add_pack_survives_a_live_redraw(stock):
    p = stock
    open_card(p)
    moves = p.locator("table.inv-card tbody tr")
    before = moves.count()
    p.fill("#pack-name", "Kott 5 kg")
    p.fill("#pack-size", "5")
    redraw_under_way(p, CARD)
    press_across_the_redraw(p, p.locator("#pack-add"))
    expect(p.locator("#inv-packs li[data-pack='Kott 5 kg']")).to_have_count(1)
    expect(moves).to_have_count(before + 1, timeout=10_000)       # the redraw waited, it was not dropped


def test_a_press_on_a_source_document_survives_a_live_redraw(stock):
    p = stock
    open_card(p)
    moves = p.locator("table.inv-card tbody tr")
    before = moves.count()
    redraw_under_way(p, CARD)
    press_across_the_redraw(p, p.locator(".movement-receipt summary").first)
    expect(moves).to_have_count(before + 1, timeout=10_000)
    expect(p.locator(".movement-receipt[open]")).to_have_count(1)
    expect(p.locator(".movement-receipt[open]")).to_contain_text("A-4001")


def test_a_press_in_the_stock_list_survives_a_live_redraw(stock):
    p = stock
    redraw_under_way(p, r"/inventory/stock$")
    press_across_the_redraw(p, p.locator("tr[data-item]:has(td:text-is('Kartul')) button"))
    expect(p.locator("#inv-packs")).to_be_visible()


def test_typing_goes_on_through_a_live_redraw(stock):
    """The field keeps the keyboard and the caret: the second half of the name is not typed into nothing."""
    p = stock
    open_card(p)
    moves = p.locator("table.inv-card tbody tr")
    before = moves.count()
    redraw_under_way(p, CARD)
    p.locator("#pack-name").press_sequentially("Kott kg")
    p.keyboard.press("ArrowLeft")
    p.keyboard.press("ArrowLeft")
    p.evaluate("window.letGo()")
    expect(moves).to_have_count(before + 1, timeout=10_000)
    p.keyboard.type("5 ")
    expect(p.locator("#pack-name")).to_have_value("Kott 5 kg")


def test_a_press_that_ends_elsewhere_does_not_stop_live_updates(stock):
    p = stock
    open_card(p)
    moves = p.locator("table.inv-card tbody tr")
    before = moves.count()
    redraw_under_way(p, CARD)
    box = p.locator("#pack-add").bounding_box()
    p.mouse.move(box["x"] + 5, box["y"] + 5)
    p.mouse.down()
    p.evaluate("window.letGo()")
    p.mouse.move(2, 2)
    p.mouse.up()                                                  # let go away from the button: no click
    expect(moves).to_have_count(before + 1, timeout=10_000)
    expect(p.locator("#inv-packs .dialog-error")).to_have_text("")


def test_space_on_a_button_survives_a_live_redraw(stock):
    p = stock
    redraw_under_way(p, r"/inventory/stock$")
    p.locator("tr[data-item]:has(td:text-is('Kartul')) button").focus()
    p.keyboard.down(" ")
    p.evaluate("window.letGo()")
    p.wait_for_timeout(500)
    p.keyboard.up(" ")
    expect(p.locator("#inv-packs")).to_be_visible()


def test_losing_the_window_during_a_press_does_not_stop_live_updates(stock):
    """The release may never reach the page (another window took over): the redraw must still come."""
    p = stock
    open_card(p)
    moves = p.locator("table.inv-card tbody tr")
    before = moves.count()
    redraw_under_way(p, CARD)
    p.locator("#pack-name").dispatch_event("pointerdown", {"button": 0})
    p.evaluate("window.letGo()")
    p.wait_for_timeout(500)
    expect(moves).to_have_count(before)                           # still pressed: nothing is redrawn
    p.evaluate("window.dispatchEvent(new Event('blur'))")
    expect(moves).to_have_count(before + 1, timeout=3_000)        # at once, not when the longest press runs out


def test_a_finger_opens_what_it_pressed(stock):
    """A finger's click comes after it lifts, and on what is there by then: the redraw waits for the click."""
    p = stock
    open_card(p)
    moves = p.locator("table.inv-card tbody tr")
    before = moves.count()
    redraw_under_way(p, CARD)
    source = p.locator(".movement-receipt summary").first
    source.scroll_into_view_if_needed()
    box = source.bounding_box()
    cdp = p.context.new_cdp_session(p)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [
        {"x": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2}]})
    p.evaluate("window.letGo()")
    p.wait_for_timeout(500)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    expect(moves).to_have_count(before + 1, timeout=10_000)
    expect(p.locator(".movement-receipt[open]")).to_contain_text("A-4001")


def test_lifting_one_of_two_fingers_does_not_end_the_press(stock):
    """AION's review of #291: two fingers down, one up - the other is still on a button."""
    p = stock
    open_card(p)
    moves = p.locator("table.inv-card tbody tr")
    before = moves.count()
    redraw_under_way(p, CARD)
    box = p.locator("#inv-packs").bounding_box()
    one = {"x": box["x"] + 5, "y": box["y"] + 5, "id": 1}
    two = {"x": box["x"] + 60, "y": box["y"] + 5, "id": 2}
    p.evaluate("""() => { window.seen = [];
        for (const t of ['pointerdown', 'pointerup', 'pointercancel'])
            document.addEventListener(t, () => window.seen.push(t), true); }""")
    cdp = p.context.new_cdp_session(p)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [one]})
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [two]})
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": [two]})
    p.wait_for_function("window.seen.length === 3")
    assert p.evaluate("window.seen") == ["pointerdown", "pointerdown", "pointerup"]
    p.evaluate("window.letGo()")
    p.wait_for_timeout(1000)
    expect(moves).to_have_count(before)                           # the first finger is still down
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    expect(moves).to_have_count(before + 1, timeout=10_000)


def test_a_mouse_click_does_not_end_a_press_of_the_space_bar(stock):
    p = stock
    redraw_under_way(p, r"/inventory/stock$")
    p.locator("tr[data-item]:has(td:text-is('Kartul')) button").focus()
    p.keyboard.down(" ")
    p.locator("body").dispatch_event("pointerdown", {"button": 0, "pointerId": 1, "pointerType": "mouse"})
    p.locator("body").dispatch_event("pointerup", {"button": 0, "pointerId": 1, "pointerType": "mouse"})
    p.evaluate("window.letGo()")
    p.wait_for_timeout(500)
    p.keyboard.up(" ")
    expect(p.locator("#inv-packs")).to_be_visible()
