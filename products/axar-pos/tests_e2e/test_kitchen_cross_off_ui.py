"""The cook ticks each item off as it is made; the last tick is "Märgi valmis" and only it calls the waiter."""
from playwright.sync_api import expect

from test_cashier_ui import add
from test_cross_device_orders import device, open_table  # noqa: F401  (fixture)


def test_the_cook_ticks_items_off_one_by_one(device, server):  # noqa: F811
    waiter, cook, second = device(), device(), device()
    for screen in (cook, second):
        screen.click('[data-mode="kitchen"]')
    open_table(waiter, "Terrass 01")
    for name in ("Päevasupp", "Kaneelisaiake", "Latte"):
        add(waiter, name, 1)
    waiter.click("#send-button")
    mine, other = (s.locator(".ticket", has_text="Terrass 01") for s in (cook, second))
    ticks = mine.locator(".line-tick")
    expect(ticks).to_have_count(3)
    soup = mine.get_by_role("button", name="Tehtud: 1 × Päevasupp")
    box = soup.bounding_box()
    assert box["width"] >= 48 and box["height"] >= 48
    soup.click()
    expect(soup).to_have_attribute("aria-pressed", "true")
    expect(other.get_by_role("button", name="Tehtud: 1 × Päevasupp")).to_have_attribute("aria-pressed", "true", timeout=3000)   # at once
    expect(mine).to_have_attribute("data-status", "in_progress")
    expect(waiter.locator("#table-delivered-button")).to_be_hidden()
    soup.click()                                                                    # a mistake: the same press takes it back
    expect(soup).to_have_attribute("aria-pressed", "false")
    for i in range(3):
        ticks.nth(i).click()
        if i < 2:
            expect(ticks.nth(i)).to_have_attribute("aria-pressed", "true")
    expect(mine).to_have_attribute("data-status", "ready")
    expect(mine.locator(".line-tick")).to_have_count(0)
    expect(waiter.locator("#table-delivered-button")).to_be_visible()


def test_one_item_needs_no_tick(device, server):  # noqa: F811
    waiter, cook = device(), device()
    cook.click('[data-mode="kitchen"]')
    open_table(waiter, "Terrass 01")
    add(waiter, "Päevasupp", 1)
    waiter.click("#send-button")
    t = cook.locator(".ticket", has_text="Terrass 01")
    expect(t.locator(".ticket-ready")).to_be_visible()
    expect(t.locator(".line-tick")).to_have_count(0)
