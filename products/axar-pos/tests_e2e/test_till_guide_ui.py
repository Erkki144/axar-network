"""#32 till guide (owner 17.12): "? Juhend" shows a new cashier which control to press next.

The guide points with a ring and an arrow, and never presses anything itself. It moves on when
the till state changes and goes back when the cashier leaves a step (closes the dialog).

  cash sale at a 1024 x 768 till: float 50,00 · 1 x Kohv 2,50 paid with 5,00
  steps: open the till → (Kiirmüük is already open) → product → Sularaha → tender → next customer
  the guide alone for 1,5 s: 0 POST/PUT/PATCH/DELETE requests, the till stays closed
  Escape with the pay dialog open closes the dialog only, and the guide goes back to "Sularaha"
  expected after the sale: 1 sale of 2,50, drawer expected 52,50

  refund on a phone: the guide walks Vahetus → Tagasta… → Kinnita tagastus → Valmis
  expected: 1 Kohv refunded, 2,50 out of the drawer (52,50 → 50,00)

Every guide control is 48 x 48 px or more and its text meets WCAG AA contrast. The control the guide
points at is never covered (phone bottom bar, mini cart, the guide panel itself), also on a portrait
tablet (768 x 1024) where the pay button sits under the panel's first position.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

from test_cashier_ui import add, open_drawer, pay, sales, wait_quote
from test_till_contrast_ui import LOW_CONTRAST, SMALL_TARGETS

WRITES = ("POST", "PUT", "PATCH", "DELETE")


def ring_on(page: Page, selector: str):
    """The guide's ring is drawn around exactly this control (its centre is inside the ring)."""
    expect(page.locator("#guide-ring")).to_be_visible()
    page.wait_for_function(
        """(sel) => { const t = [...document.querySelectorAll(sel)].find((e) => e.getBoundingClientRect().width > 0);
          const r = document.getElementById('guide-ring').getBoundingClientRect();
          if (!t) return false; const b = t.getBoundingClientRect(); const x = b.left + b.width / 2, y = b.top + b.height / 2;
          const top = document.elementFromPoint(x, y);   // nothing (bottom bar, mini cart, the guide) covers it
          return x > r.left && x < r.right && y > r.top && y < r.bottom && r.width < b.width + 20 && r.height < b.height + 20
            && top !== null && t.contains(top); }""",
        arg=selector)


def step(page: Page, task: str, index: int):
    panel = page.locator("#guide-panel")
    expect(panel).to_have_attribute("data-state", "step")
    expect(panel).to_have_attribute("data-task", task)
    expect(panel).to_have_attribute("data-step", str(index))


def test_cash_sale_guide_points_and_never_presses(tablet, server):
    writes: list[str] = []
    tablet.on("request", lambda r: writes.append(f"{r.method} {r.url}") if r.method in WRITES else None)

    tablet.click("#guide-button")
    expect(tablet.locator("#guide-button")).to_have_attribute("aria-expanded", "true")
    expect(tablet.locator("#guide-panel")).to_have_attribute("data-state", "menu")
    tablet.click("#guide-task-cash-sale")
    step(tablet, "cash-sale", 0)
    ring_on(tablet, "#open-drawer")
    expect(tablet.locator("#guide-text")).to_contain_text("Ava kassavahetus")

    tablet.wait_for_timeout(1500)                 # dry-run: the guide only looks
    assert writes == []
    expect(tablet.locator("#open-drawer")).to_be_visible()

    open_drawer(tablet, "50,00")
    step(tablet, "cash-sale", 2)                  # step 1 (Kiirmüük) is already done
    ring_on(tablet, "#product-grid button.product")
    add(tablet, "Kohv"); wait_quote(tablet)
    step(tablet, "cash-sale", 3)
    ring_on(tablet, "#pay-button")

    tablet.click("#pay-button")
    step(tablet, "cash-sale", 4)
    ring_on(tablet, "#tender-input")
    # docked above the dialog: the guide covers none of the dialog (tender, quick amounts, confirm)
    assert tablet.evaluate("""() => { const a = document.querySelector('#modal .dialog').getBoundingClientRect();
      const b = document.getElementById('guide-panel').getBoundingClientRect();
      return b.bottom <= a.top || b.top >= a.bottom || b.right <= a.left || b.left >= a.right; }""")
    tablet.keyboard.press("Escape")               # Escape belongs to the dialog while it is open
    expect(tablet.locator("#modal")).to_be_hidden()
    expect(tablet.locator("#guide-panel")).to_be_visible()
    step(tablet, "cash-sale", 3)                  # back to "Sularaha"
    ring_on(tablet, "#pay-button")

    pay(tablet, "5,00")
    step(tablet, "cash-sale", 5)
    ring_on(tablet, "#next-customer")
    tablet.click("#next-customer")
    expect(tablet.locator("#guide-panel")).to_have_attribute("data-state", "done")
    expect(tablet.locator("#guide-ring")).to_be_hidden()

    got = sales(server)
    assert [(s["payment_method"], s["total_cents"]) for s in got] == [("cash", 250)]
    reg = server.api("/api/v1/registers")[0]["id"]
    assert server.api(f"/api/v1/registers/{reg}/drawer")["drawer"]["expected_cents"] == 5250

    tablet.keyboard.press("Escape")               # no dialog open: Escape closes the guide
    expect(tablet.locator("#guide-panel")).to_have_count(0)
    expect(tablet.locator("#guide-ring")).to_have_count(0)
    expect(tablet.locator("#guide-button")).to_be_focused()
    expect(tablet.locator("#guide-button")).to_have_attribute("aria-expanded", "false")


def test_refund_guide_walks_the_manager_view(phone, server):
    open_drawer(phone)
    add(phone, "Kohv", 2)
    pay(phone, "5,00")
    phone.click("#next-customer")

    phone.click("#guide-button")
    phone.click("#guide-task-refund")
    step(phone, "refund", 0)
    ring_on(phone, '[data-mode="manager"]')
    phone.click('[data-mode="manager"]')
    step(phone, "refund", 1)
    ring_on(phone, "#sales-list .sale-actions button:not(.sale-receipt)")
    phone.locator("#sales-list button", has_text="Tagasta").first.click()
    step(phone, "refund", 2)
    ring_on(phone, "#confirm-refund")
    phone.locator('button[aria-label="Tagasta veel: Kohv"]').click()
    phone.fill("#refund-reason", "klient muutis meelt")
    phone.click("#confirm-refund")
    expect(phone.locator("#refund-paid")).to_have_text("Välja 2,50 €")
    step(phone, "refund", 3)
    phone.locator("#modal-content button.primary-btn", has_text="Valmis").click()
    expect(phone.locator("#guide-panel")).to_have_attribute("data-state", "done")

    sale = server.api(f"/api/v1/sales/{sales(server)[0]['id']}")
    assert sale["lines"][0]["refunded_quantity"] == 1
    reg = server.api("/api/v1/registers")[0]["id"]
    assert server.api(f"/api/v1/registers/{reg}/drawer")["drawer"]["expected_cents"] == 5000 + 500 - 250


def test_guide_controls_meet_contrast_and_touch_size(browser, server):
    for w, h in ((1024, 768), (390, 844)):
        ctx = browser.new_context(viewport={"width": w, "height": h})
        p = ctx.new_page()
        p.goto(f"{server.base}/one/")
        p.wait_for_selector("#product-grid .product")
        p.click("#guide-button")
        menu = (p.evaluate(LOW_CONTRAST), p.evaluate(SMALL_TARGETS))
        p.click("#guide-task-card-sale")
        p.wait_for_selector("#guide-panel[data-state=step]")
        on_step = (p.evaluate(LOW_CONTRAST), p.evaluate(SMALL_TARGETS))
        for state, (low, small) in (("menu", menu), ("step", on_step)):
            assert low == [], (w, h, state, low)
            assert small == [], (w, h, state, small)
        # the panel never covers the control it points at
        assert p.evaluate("""() => { const a = document.getElementById('guide-ring').getBoundingClientRect();
          const b = document.getElementById('guide-panel').getBoundingClientRect();
          return a.right < b.left || a.left > b.right || a.bottom < b.top || a.top > b.bottom; }""")
        ctx.close()


@pytest.mark.parametrize("w,h", [(390, 844), (768, 1024)])
def test_panel_never_covers_the_pay_button(browser, server, w, h):
    """On a portrait tablet the pay button sits at the bottom, where the panel opens: the panel moves up.
    On a phone the button is scrolled to the middle, clear of the fixed bottom bar and of the panel."""
    ctx = browser.new_context(viewport={"width": w, "height": h})
    page = ctx.new_page()
    page.goto(f"{server.base}/one/")
    page.wait_for_selector("#product-grid .product")
    open_drawer(page)
    add(page, "Kohv"); wait_quote(page)
    page.click("#guide-button")
    page.click("#guide-task-cash-sale")
    step(page, "cash-sale", 3)
    ring_on(page, "#pay-button")
    page.wait_for_function("""() => { const a = document.getElementById('guide-ring').getBoundingClientRect();
      const b = document.getElementById('guide-panel').getBoundingClientRect();
      return a.right < b.left || a.left > b.right || a.bottom < b.top || a.top > b.bottom; }""", timeout=3000)
    ctx.close()


def test_guide_button_can_be_hidden_on_this_device_and_brought_back(tablet, server):
    """Owner 17.12: a tick in the guide hides "? Juhend" on this till only; Vahetus brings it back.

    expected: hidden after the tick and after a reload; 0 write requests (nothing goes to the server);
    a second browser (another till) still shows the button; the Vahetus tick shows it again, also after a reload.
    """
    writes: list[str] = []
    tablet.on("request", lambda r: writes.append(f"{r.method} {r.url}") if r.method in WRITES else None)
    tablet.click("#guide-button")
    tablet.click("#guide-hide")                                       # the panel closes at once
    expect(tablet.locator("#guide-button")).to_be_hidden()
    expect(tablet.locator("#guide-panel")).to_have_count(0)
    expect(tablet.locator("#announcer")).to_contain_text("Tehingud ja vahetus")

    tablet.reload(); tablet.wait_for_selector("#product-grid .product")
    expect(tablet.locator("#guide-button")).to_be_hidden()

    other = tablet.context.browser.new_context(viewport={"width": 1024, "height": 768}).new_page()
    other.goto(f"{server.base}/one/"); other.wait_for_selector("#product-grid .product")
    expect(other.locator("#guide-button")).to_be_visible()          # per device, not per company
    other.context.close()

    tablet.click('[data-mode="manager"]')
    show = tablet.locator("#guide-show")
    expect(show).not_to_be_checked()
    tablet.check("#guide-show")
    expect(tablet.locator("#guide-button")).to_be_visible()
    tablet.reload()                                                   # the till reopens in Vahetus
    expect(tablet.locator("#guide-show")).to_be_visible()
    expect(tablet.locator("#guide-button")).to_be_visible()
    expect(tablet.locator("#guide-show")).to_be_checked()
    tablet.uncheck("#guide-show")                                     # and hidden again from Vahetus
    expect(tablet.locator("#guide-button")).to_be_hidden()
    assert writes == []
