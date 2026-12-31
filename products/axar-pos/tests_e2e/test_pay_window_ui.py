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
    expect(button.locator("small")).to_have_text("tagasi 2,50 € · tasuda jääb 2,50 €")
    phone.locator("#method-card").click()
    expect(button).to_have_text("Saada terminali 2,50 €tasuda jääb 2,50 €")


@pytest.mark.parametrize("width,height,touch", [(390, 844, True), (1024, 768, True), (1366, 768, False), (1280, 800, False)])
def test_a_part_payment_is_seen_whole_without_scrolling(browser, server, width, height, touch):
    ctx = browser.new_context(viewport={"width": width, "height": height}, has_touch=touch)
    p = ctx.new_page()
    p.goto(f"{server.base}/one/")
    p.wait_for_selector("#product-grid .product")
    open_drawer(p)
    add(p, "Kohv", 2)
    add(p, "Päevasupp")
    wait_quote(p)
    p.click("#split-button")
    p.click("#method-cash")
    p.fill("#bill-amount", "5")                                                       # the most notes there can be
    p.fill("#bill-tendered", "20")
    expect(p.locator("#bill-change")).to_have_text("15,00 €")
    for method in ("cash", "card", "transfer"):
        p.click(f"#method-{method}")
        for name in ("#dialog-title", "#bill-remaining", "#method-transfer", "#bill-amount", "#bill-confirm",
                     *(["#bill-tendered", "#bill-change", "#cash-quick button:last-child"] if method == "cash" else [])):
            assert in_window(p, name), (method, name)
        over = p.locator(".dialog").evaluate("d => [d.scrollHeight - d.clientHeight, d.scrollWidth - d.clientWidth]")
        assert max(over) <= 1, (method, over)
        assert p.locator(".bill-fields label").evaluate_all("ls => ls.every(l => l.scrollWidth <= l.clientWidth)"), method
        assert p.locator(".bill-fields button").evaluate_all("bs => bs.every(b => b.scrollWidth <= b.clientWidth)"), method
        if method == "cash":                                                          # the two sums stand level
            a, b = (p.locator(x).bounding_box() for x in ("#bill-amount", "#bill-tendered"))
            assert (a["y"], a["height"]) == (b["y"], b["height"])
    ctx.close()


@pytest.mark.parametrize("width,height", [(390, 844), (1024, 768)])
def test_a_big_bill_shared_evenly_is_seen_whole_too(browser, server, width, height):
    ctx = browser.new_context(viewport={"width": width, "height": height}, has_touch=True)
    p = ctx.new_page()
    p.goto(f"{server.base}/one/")
    p.wait_for_selector("#product-grid .product")
    open_drawer(p)
    add(p, "Raamat", 12)                                                              # 191,88 €: three figures everywhere
    wait_quote(p)
    p.click("#split-button")
    p.click("#method-cash")
    p.click("[data-how=even]")
    p.fill("#bill-tendered", "200")
    expect(p.locator("#bill-confirm")).to_have_text("Võta sularaha 95,95 €tagasi 104,05 € · tasuda jääb 95,93 €")
    assert p.locator(".dialog").evaluate("d => d.scrollHeight <= d.clientHeight + 1 && d.scrollWidth <= d.clientWidth")
    left, back = (p.locator(x).bounding_box() for x in ("#bill-remaining", "#bill-change"))
    assert left["y"] == back["y"] and left["x"] + left["width"] < back["x"]            # one line, not under each other
    assert p.locator("#bill-confirm small").evaluate("n => n.getClientRects().length === 1 && n.offsetHeight < 24")
    ctx.close()


@pytest.mark.parametrize("width,height", [(360, 640), (390, 844), (1024, 768), (1366, 768)])
def test_every_way_to_share_and_to_pay_fits(browser, server, width, height):
    """Owner 01.01: "Mahuta jah kenasti ära". Each way to share with each way to pay, also on a small phone."""
    ctx = browser.new_context(viewport={"width": width, "height": height}, has_touch=True)
    p = ctx.new_page()
    p.goto(f"{server.base}/one/")
    p.wait_for_selector("#product-grid .product")
    open_drawer(p)
    for name in ("Kohv", "Latte", "Päevasupp", "Võileib"):
        add(p, name)
    wait_quote(p)
    p.locator("#split-button").evaluate("b => b.click()")
    bad = []
    for how in ("sum", "even"):
        p.click(f"[data-how={how}]")
        for method in ("cash", "card", "transfer"):
            p.click(f"#method-{method}")
            over = p.locator(".dialog").evaluate("d => [d.scrollHeight - d.clientHeight, d.scrollWidth - d.clientWidth]")
            shut, title, hero = (p.locator(x).bounding_box() for x in ("#close-modal", "#dialog-title", ".pay-hero"))
            words = p.evaluate("""() => { const r = document.createRange(); r.selectNodeContents(document.querySelector('#dialog-title')); return r.getBoundingClientRect().right; }""")
            cut = p.locator(".bill-fields :is(label, button)").evaluate_all("xs => xs.filter(x => x.scrollWidth > x.clientWidth).map(x => x.textContent)")
            if max(over) > 1 or cut or words > shut["x"] or shut["y"] + shut["height"] > hero["y"] or not in_window(p, "#bill-confirm"):
                bad.append((how, method, over, cut, words, shut, hero["y"]))
    assert bad == []
    p.click("#method-cash")
    a, b = (p.locator(x).bounding_box() for x in ("#bill-amount", "#bill-tendered"))
    assert (a["y"], a["width"]) == (b["y"], b["width"])
    ctx.close()
