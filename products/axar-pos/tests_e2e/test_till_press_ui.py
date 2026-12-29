"""F75: the till, the tables and the kitchen screen keep a press that a redraw comes in the middle of.

Orders, prices and quotes arrive while people are tapping. A redraw that takes the pressed button off the page
loses a mouse press without a word; under a finger it is worse: the browser looks up what is there when the
finger lifts, so the tap lands on whatever has moved into that place - in the kitchen, another table's ticket.
Here the redraw is held and let go exactly in the middle of the press, so the fault appears every time.
"""

from __future__ import annotations

import httpx
import pytest
from playwright.sync_api import expect

from conftest import HEADERS
from test_cashier_ui import add, open_drawer, pay, wait_quote
from test_cross_device_orders import device, open_table  # noqa: F401  (fixture)
from test_live_redraw_press_ui import HOLD

KITCHEN = {**HEADERS, "X-Role": "manager"}
TICKETS = r"/kitchen/tickets(\?|$)"


def hold(page, pattern):
    page.evaluate(HOLD, pattern)


def let_go(page):
    """The held answer arrives, and the page gets all the time it needs to draw it."""
    page.evaluate("window.letGo()")
    page.wait_for_timeout(500)


def middle(target):
    """Where to press. Playwright finds the button and measures it in two steps, and a redraw may come between:
    a button that is off the page measures 0,0, and the press went to the corner of the screen (CI 25.12)."""
    for _ in range(20):
        expect(target).to_be_visible()
        spots = target.evaluate_all("""(all) => all.map((e) => { e.scrollIntoView({ block: 'nearest' });
            const b = e.getBoundingClientRect(); return e.isConnected && [b.x + b.width / 2, b.y + b.height / 2]; })""")
        assert len(spots) <= 1, spots
        if spots and spots[0]:
            return spots[0]
    raise AssertionError("the button is redrawn all the time")


class Mouse:
    def __init__(self, page):
        self.page = page

    def down(self, target):
        self.page.mouse.move(*middle(target))
        self.page.mouse.down()

    def up(self):
        self.page.mouse.up()


class Finger:
    """Real touch input (the browser itself makes the click out of it), not made-up events."""

    def __init__(self, page):
        self.cdp = page.context.new_cdp_session(page)

    def down(self, target):
        x, y = middle(target)
        self.cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})

    def up(self):
        self.cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})


HANDS = pytest.mark.parametrize("hand", [Mouse, Finger], ids=["mouse", "finger"])


def order(waiter, table, *items):
    open_table(waiter, table)
    for name in items:
        add(waiter, name)
    waiter.click("#send-button")
    expect(waiter.locator("#order-message")).to_contain_text("saadetud")


def tickets(server):
    rows = httpx.get(f"{server.base}/api/v1/kitchen/tickets", headers=HEADERS).json()
    return {t["ticket_no"]: t for t in rows}


def card(page, no):
    return page.locator(f'.ticket[data-ticket="{no}"]')


@pytest.fixture
def kitchen(device):  # noqa: F811
    """A waiter, and a kitchen screen with the tickets of two tables on it."""
    waiter, cook = device(), device()
    order(waiter, "Laud 01", "Päevasupp")
    order(waiter, "Laud 02", "Päevasupp")
    cook.click('[data-mode="kitchen"]')
    expect(cook.locator(".ticket")).to_have_count(2)
    cook.waiter = waiter
    return cook


def test_a_button_redrawn_while_it_is_measured_is_measured_again(kitchen):
    """The helper above, not the till: the first button found is taken away before it is measured."""
    b = card(kitchen, 1).locator(".ticket-ready")
    want = middle(b)
    kitchen.evaluate("""() => { const f = Element.prototype.scrollIntoView; let once = true;
        Element.prototype.scrollIntoView = function (o) {
            if (once) { once = false; const c = this.closest('.ticket'); c.replaceWith(c.cloneNode(true)); }
            return f.call(this, o); }; }""")
    assert middle(b) == want and want != [0, 0]


@HANDS
def test_a_press_on_a_ticket_survives_a_new_order(kitchen, server, hand):
    cook, h = kitchen, hand(kitchen)
    hold(cook, TICKETS)
    order(kitchen.waiter, "Laud 03", "Päevasupp")
    cook.wait_for_function("window.held > 0")
    h.down(card(cook, 1).locator(".ticket-start"))
    let_go(cook)
    h.up()
    expect(card(cook, 1)).to_have_attribute("data-status", "in_progress")
    expect(card(cook, 3)).to_be_visible()                          # the redraw waited, it was not dropped
    assert {no: t["status"] for no, t in tickets(server).items()} == {1: "in_progress", 2: "new", 3: "new"}


@HANDS
def test_a_press_never_lands_on_another_tables_ticket(kitchen, server, hand):
    """Somebody else finishes #1 while the cook is pressing on #1's neighbour: #3 moves into #2's place."""
    cook, h = kitchen, hand(kitchen)
    order(kitchen.waiter, "Laud 03", "Päevasupp")
    expect(cook.locator(".ticket")).to_have_count(3)
    hold(cook, TICKETS)
    r = httpx.post(f"{server.base}/api/v1/kitchen/tickets/{tickets(server)[1]['id']}/ready", headers=KITCHEN)
    assert r.status_code == 200, r.text
    cook.wait_for_function("window.held > 0")
    h.down(card(cook, 2).locator(".ticket-ready"))
    let_go(cook)
    h.up()
    expect(card(cook, 2)).to_have_attribute("data-status", "ready")
    expect(card(cook, 1)).to_have_attribute("data-status", "ready")
    assert {no: t["status"] for no, t in tickets(server).items()} == {1: "ready", 2: "ready", 3: "new"}


@HANDS
def test_the_answer_to_one_ticket_does_not_eat_the_press_on_the_next(kitchen, server, hand):
    cook, h = kitchen, hand(kitchen)
    # Both the answer and the list that the live event asks for: else #2 may move before it is pressed.
    hold(cook, r"/kitchen/tickets(/[^/]+/ready|\?.*)?$")
    h.down(card(cook, 1).locator(".ticket-ready"))
    h.up()
    cook.wait_for_function("window.held > 0")
    h.down(card(cook, 2).locator(".ticket-ready"))
    let_go(cook)
    h.up()
    for no in (1, 2):
        expect(card(cook, no)).to_have_attribute("data-status", "ready")
    assert {no: t["status"] for no, t in tickets(server).items()} == {1: "ready", 2: "ready"}


def test_something_resting_on_the_kitchen_screen_does_not_hide_new_orders(kitchen):
    """A cloth or a pan on the glass is a press that never ends: after 5 s the orders come through anyway."""
    cook, h = kitchen, Finger(kitchen)
    h.down(card(cook, 1).locator(".ticket-head"))
    order(kitchen.waiter, "Laud 03", "Päevasupp")
    cook.wait_for_timeout(1000)
    expect(card(cook, 3)).to_have_count(0)
    expect(card(cook, 3)).to_be_visible(timeout=8_000)
    h.up()


@HANDS
def test_a_press_on_a_table_survives_a_live_redraw(device, hand):  # noqa: F811
    waiter, other = device(), device()
    h = hand(waiter)
    waiter.click('[data-mode="tables"]')
    expect(waiter.locator("#table-grid .table-card", has_text="Laud 02")).to_be_visible()
    waiter.wait_for_timeout(500)
    hold(waiter, r"/api/v1/tables$")
    open_table(other, "Laud 01")
    add(other, "Kohv")
    waiter.wait_for_function("window.held > 0")
    h.down(waiter.locator("#table-grid .table-card", has_text="Laud 02"))
    let_go(waiter)
    h.up()
    expect(waiter.locator("#basket-title")).to_contain_text("Laud 02")
    expect(waiter.locator("#table-grid .table-card", has_text="Laud 01")).to_contain_text("1 tk", timeout=10_000)


@HANDS
def test_the_price_answer_does_not_eat_the_next_plus(device, hand):  # noqa: F811
    """Counter sale: the price of the first item comes back while "+" is being pressed."""
    till = device()
    h = hand(till)
    open_drawer(till)
    till.wait_for_timeout(500)
    hold(till, r"/sales/quote$")
    add(till, "Kohv")
    till.wait_for_function("window.held > 0")
    h.down(till.locator('.cart-row button[aria-label="Lisa: Kohv"]'))
    let_go(till)
    h.up()
    expect(till.locator("#basket-count")).to_have_text("2")
    wait_quote(till)
    expect(till.locator(".cart-row .cart-price")).not_to_have_text("…")


@HANDS
def test_the_saved_line_does_not_eat_the_next_plus_on_a_table_bill(device, server, hand):  # noqa: F811
    till = device()
    h = hand(till)
    open_drawer(till)
    open_table(till, "Laud 01")
    add(till, "Kohv")
    expect(till.locator("#basket-count")).to_have_text("1")
    wait_quote(till)
    hold(till, r"/orders/[^/]+/lines$")
    plus = till.locator('.cart-row button[aria-label="Lisa: Kohv"]')
    h.down(plus)
    h.up()
    till.wait_for_function("window.held > 0")
    h.down(plus)
    let_go(till)
    h.up()
    expect(till.locator("#basket-count")).to_have_text("3")
    wait_quote(till)
    bills = [t["open_order"] for t in server.api("/api/v1/tables") if t["open_order"]]
    assert [b["item_count"] for b in bills] == [3]


def test_the_basket_is_kept_even_while_its_drawing_waits(device):  # noqa: F811
    """A second finger rests on the screen: the line just added is already saved in the tab."""
    till = device()
    till.wait_for_timeout(500)
    till.locator("#basket-title").dispatch_event("pointerdown", {"button": 0, "pointerId": 77})
    till.locator('#product-grid button[aria-label^="Lisa ostukorvi: Kohv,"]').evaluate("(b) => b.click()")
    assert till.evaluate("Object.values(sessionStorage).some((v) => /\"qty\":\\{\"\\d+\":1\\}/.test(v))")
    till.locator("#basket-title").dispatch_event("pointerup", {"button": 0, "pointerId": 77})
    expect(till.locator("#basket-count")).to_have_text("1")


@HANDS
@pytest.mark.parametrize("late", ["receipt.txt", "kitchen"])
def test_the_next_customer_is_served_while_the_receipt_arrives(phone, server, hand, late):
    """The receipt (and the number of the kitchen's order) came between the press and the release, pushed the button
    140 px down, and the dialog stayed: the press was lost without a word."""
    open_drawer(phone)
    add(phone, "Kohv")
    hold(phone, rf"/api/v1/sales/[^/]+/{late}$")
    pay(phone, "10,00")
    phone.wait_for_function("window.held > 0")
    h = hand(phone)
    h.down(phone.locator("#next-customer"))
    let_go(phone)
    h.up()
    expect(phone.locator("#modal")).to_be_hidden()
    expect(phone.locator("#basket-count")).to_have_text("0")


@pytest.mark.parametrize("w,h", [(390, 844), (1280, 800)])
@pytest.mark.parametrize("name", ["Kohv", "Mineraalvesi 0,5 l"], ids=["for the bar", "nothing to make"])
def test_the_next_customer_button_stands_still(phone, server, name, w, h):
    """Aimed at and pressed a moment later: the line of the kitchen went away or the receipt came, the button moved, and
    the press fell beside it (seen with the clicks written down: 6 ms after the move)."""
    phone.set_viewport_size({"width": w, "height": h})
    open_drawer(phone)
    add(phone, name)
    phone.evaluate("""() => { window.spots = new Set(); const look = () => { const b = document.querySelector('#next-customer');
        if (b && b.getClientRects().length) { const r = b.getBoundingClientRect(); window.spots.add(`${Math.round(r.x)},${Math.round(r.y)}`); }
        requestAnimationFrame(look); }; look(); }""")
    hold(phone, r"/api/v1/sales/[^/]+/(receipt.txt|kitchen)$")
    pay(phone, "10,00")
    phone.wait_for_function("window.held > 0 && window.spots.size > 0")
    let_go(phone)
    expect(phone.locator("#receipt")).to_contain_text("Tšekk nr")
    phone.wait_for_timeout(200)
    assert len(phone.evaluate("[...window.spots]")) == 1
    b = phone.locator("#next-customer").bounding_box()
    assert b["y"] + b["height"] <= h


@HANDS
@pytest.mark.parametrize("state", ["closed", "open", "open and more money"])
def test_the_till_button_is_pressed_while_the_drawer_is_read_again(phone, server, hand, state):
    """Every word of the live stream reads the drawer again, and „Ava kassa“ was built anew each time, also when nothing
    had changed: the press was lost, the shift did not open (local run 29.12)."""
    if state != "closed":
        open_drawer(phone)
        phone.wait_for_timeout(500)
    if state == "open and more money":
        def more(route):
            got = route.fetch().json()
            got["drawer"]["expected_cents"] += 1000
            route.fulfill(json=got)
        phone.route("**/api/v1/registers/*/drawer", more)
    hold(phone, r"/api/v1/registers/\d+/drawer$")
    phone.evaluate("dispatchEvent(new Event('online'))")
    phone.wait_for_function("window.held > 0")
    h = hand(phone)
    h.down(phone.locator("#open-drawer" if state == "closed" else "#drawer-menu"))
    let_go(phone)
    h.up()
    expect(phone.locator("#confirm-open-drawer" if state == "closed" else "#menu-close-drawer")).to_be_visible()
    if state == "open and more money":
        expect(phone.locator("#drawer-menu strong")).to_have_text("60,00 €")
