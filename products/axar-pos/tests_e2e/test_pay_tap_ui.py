"""#60 UX gate: a tap on "Sularaha" / "Kaart" is never silently lost.

Found 15.12 (CI browser-e2e on #161, reproduced locally under 6x CPU throttling): while the till
re-priced the basket in the background - after a basket change, or because another device sent the
same bill to the kitchen - the pay button was *disabled* for 0.1-1 s. A tap in that window did
nothing: no dialog, no message (test_cross_device_orders failed with "waiting for #tender-input").
Now the button stays live while the bill settles (aria-busy) and a tap waits for the fresh server
amounts, then opens the payment. Real blocks (closed drawer, price error, offline) still disable it.

The taps are real pointer taps at the button's position (page.mouse), like a finger: a disabled
button swallows those, which is what the old code did."""

from __future__ import annotations

from playwright.sync_api import Page, expect

from test_cashier_ui import add, open_drawer, sales, wait_quote


def hold_quotes(page: Page):
    """Hold price requests until release() - the server is slow to answer."""
    state = {"open": False, "held": []}

    def handler(route):
        if state["open"]:
            route.continue_()
        else:
            state["held"].append(route)

    page.route("**/api/v1/sales/quote", handler)

    def release():
        state["open"] = True
        for r in state["held"]:
            r.continue_()
        state["held"].clear()

    return release


def tap(page: Page, selector: str):
    page.locator(selector).evaluate("(e) => e.scrollIntoView({ block: 'center' })")   # works while disabled too
    box = page.locator(selector).bounding_box()
    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)


def test_a_tap_while_the_price_is_on_its_way_opens_the_payment(tablet, server):
    open_drawer(tablet)
    add(tablet, "Kohv")
    wait_quote(tablet)
    release = hold_quotes(tablet)
    add(tablet, "Latte")                                     # re-price is now in flight
    expect(tablet.locator("#quote-state")).to_have_text("Arvutan serveris…")
    expect(tablet.locator("#pay-button")).to_have_attribute("aria-busy", "true")
    expect(tablet.locator("#total")).to_have_text("…")       # no amount is shown before the server's
    tap(tablet, "#pay-button")                               # the cashier does not wait
    tablet.wait_for_timeout(400)
    expect(tablet.locator("#tender-input")).to_have_count(0)  # nothing opens on a stale price
    release()
    expect(tablet.locator("#tender-input")).to_be_visible()   # was: the tap was lost
    expect(tablet.locator("#modal .amount").first).to_contain_text("6,30")   # 2,50 + 3,80 from the server
    expect(tablet.locator("#pay-button")).to_have_attribute("aria-busy", "false")


def test_two_taps_while_settling_open_one_payment_and_make_one_sale(tablet, server):
    open_drawer(tablet)
    add(tablet, "Kohv")
    wait_quote(tablet)
    release = hold_quotes(tablet)
    add(tablet, "Kohv")
    tap(tablet, "#pay-button")
    tap(tablet, "#pay-button")                               # impatient double tap
    release()
    expect(tablet.locator("#tender-input")).to_be_visible()
    expect(tablet.locator("#tender-input")).to_have_count(1)
    tablet.fill("#tender-input", "5,00")
    tablet.click("#confirm-payment")
    expect(tablet.locator("#change-due")).to_be_visible()
    assert len(sales(server)) == 1
    assert sales(server)[0]["total_cents"] == 500


def test_a_real_block_still_disables_the_button(tablet, server):
    """Closed drawer and a price error are blocks, not "settling": the button stays disabled."""
    add(tablet, "Kohv")
    expect(tablet.locator("#quote-state")).to_contain_text("Vahetus on suletud")
    expect(tablet.locator("#pay-button")).to_be_disabled()
    open_drawer(tablet)
    tablet.route("**/api/v1/sales/quote", lambda r: r.fulfill(status=503, json={"detail": "hoolduses"}))
    add(tablet, "Kohv")
    expect(tablet.locator("#quote-state")).to_contain_text("Hinda ei saanud serverist")
    expect(tablet.locator("#pay-button")).to_be_disabled()
    tap(tablet, "#pay-button")
    tablet.wait_for_timeout(300)
    expect(tablet.locator("#tender-input")).to_have_count(0)
