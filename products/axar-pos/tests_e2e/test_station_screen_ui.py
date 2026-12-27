"""24.12 audit: the "Baar" view finishes only the drinks; the kitchen still sees its food."""

from __future__ import annotations

from playwright.sync_api import expect

from test_cashier_ui import add
from test_cross_device_orders import device, open_table  # noqa: F401  (fixture)


def test_the_bar_view_finishes_only_the_drinks(device, server):  # noqa: F811
    waiter, bar, cook = device(), device(), device()
    for screen, st in ((bar, "bar"), (cook, "kitchen")):
        screen.click('[data-mode="kitchen"]')
        screen.click(f'#kds-filter [data-station="{st}"]')
    open_table(waiter, "Terrass 01")
    add(waiter, "Päevasupp", 1)
    add(waiter, "Latte", 1)
    waiter.click("#send-button")
    drinks, food = (s.locator(".ticket", has_text="Terrass 01") for s in (bar, cook))
    drinks.locator(".ticket-start").click()
    expect(drinks).to_have_attribute("data-status", "in_progress")
    expect(food).to_have_attribute("data-status", "new")
    drinks.locator(".ticket-ready").click()
    expect(drinks).to_have_attribute("data-status", "ready")               # done for the bar …
    [t] = server.api("/api/v1/kitchen/tickets")
    assert {ln["name"]: ln["ready"] for ln in t["lines"]} == {"Päevasupp": False, "Latte": True}
    expect(food).to_have_attribute("data-status", "new")                   # … not for the cook
    drinks.locator(".ticket-recall").click()
    expect(drinks).to_have_attribute("data-status", "new")
    drinks.locator(".ticket-ready").click()
    food.locator(".ticket-ready").click()
    expect(food).to_have_attribute("data-status", "ready")
    assert server.api("/api/v1/kitchen/tickets")[0]["ticket_status"] == "ready"
