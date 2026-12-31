"""The payment windows: what to take and what to give back are the largest things on them, and always in sight.

Before: the change was the smallest line of the cash window, and in a part payment it was scrolled away.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import expect
from test_cashier_ui import add, open_drawer, wait_quote

SIZE = "el => parseFloat(getComputedStyle(el).fontSize)"


def in_window(page, selector):
    """Whole, inside the window, and nothing lies over its middle."""
    return page.locator(selector).evaluate("""el => {
      const r = el.getBoundingClientRect(), d = el.closest('.dialog').getBoundingClientRect();
      const top = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
      return r.x >= d.x && r.right <= d.right && r.y >= d.y && r.bottom <= d.bottom && (el === top || el.contains(top)); }""")


@pytest.mark.parametrize("width,height", [(390, 844), (390, 664), (1024, 768), (1366, 768)])
def test_due_and_change_lead_the_cash_window(phone, width, height):
    phone.set_viewport_size({"width": width, "height": height})
    open_drawer(phone)
    add(phone, "Kohv", 2)
    add(phone, "Päevasupp")
    wait_quote(phone)
    phone.click("#pay-button")
    notes = phone.locator("#payment-quick button[data-note]")
    assert notes.evaluate_all("els => els.map(b => [b.dataset.note, b.textContent])") == [
        ["20", "20,00 €"], ["50", "50,00 €"], ["100", "100,00 €"]]                    # 15,00 is no banknote
    notes.first.click()
    expect(phone.locator("#change-preview")).to_have_text("9,10 €")
    for name in ("#payment-due", "#change-preview", "#confirm-payment"):
        assert in_window(phone, name), name
    assert phone.locator("#change-preview").evaluate(SIZE) >= 30
    phone.click("#confirm-payment")
    expect(phone.locator("#change-due")).to_have_text("Tagasi 9,10 €")
    assert phone.locator("#change-due strong").evaluate(SIZE) >= 38
    expect(phone.locator("#kitchen-sent strong")).to_have_text("#1")
    expect(phone.locator("#receipt")).to_contain_text("9,10 €")
    assert in_window(phone, "#next-customer")
    assert phone.locator(".dialog").evaluate("d => d.scrollWidth <= d.clientWidth")


@pytest.mark.parametrize("width", [390, 1366])
def test_the_change_of_a_part_payment_stands_on_the_button(phone, width):
    phone.set_viewport_size({"width": width, "height": 768})
    open_drawer(phone)
    add(phone, "Kohv", 2)
    wait_quote(phone)
    phone.click("#split-button")
    phone.locator("#method-cash").click()
    button = phone.locator("#bill-confirm")
    expect(button).to_have_text("Võta sularaha 5,00 €")                               # nothing to give back: nothing said
    phone.fill("#bill-tendered", "20")
    expect(button.locator("small")).to_have_text("tagasi 15,00 €")
    expect(phone.locator("#bill-change")).to_have_text("15,00 €")
    assert in_window(phone, "#bill-confirm")
    phone.fill("#bill-amount", "2,50")
    phone.fill("#bill-tendered", "5")
    expect(button.locator("small")).to_have_text("tagasi 2,50 €")
    phone.locator("#method-card").click()
    expect(button).to_have_text("Saada terminali 2,50 €")
