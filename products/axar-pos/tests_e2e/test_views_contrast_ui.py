"""UX gate UX-3 (#60, owner 15.12): the other till views and every office tab meet WCAG 2.2 AA
text contrast and the 48 x 48 CSS px target rule that UX-2 set for the sale view.

Found before the fix (1024 x 768): table states 2.65 / 3.41:1, shift statistics 2.3 / 2.95:1,
empty-state lines 3.4:1, office brand 1.44 / 2.36:1, office field labels 4.29:1, empty floor
cells 2.18:1; kitchen station filters, office fields, buttons and catalog rows 44 px high and the
"Vaba summa" checkbox 13 px. A checkbox counts by its label: the whole label row is the target."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from conftest import Server
from test_cashier_ui import add, open_drawer, wait_quote
from test_till_contrast_ui import LOW_CONTRAST

TARGETS = r"""(low) => [...document.querySelectorAll('button, [role=button], a[href], input:not([type=hidden]), select, textarea, summary')]
  .filter((e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && !e.closest('[hidden]')
    && getComputedStyle(e).visibility !== 'hidden'; })
  .map((e) => { const box = (e.type === 'checkbox' || e.type === 'radio') && e.closest('label') ? e.closest('label') : e;
    const r = box.getBoundingClientRect();
    return [(e.getAttribute('aria-label') || e.textContent || e.id).trim().slice(0, 30), Math.round(r.width), Math.round(r.height)]; })
  .filter(([, w, h]) => w < low || h < low)"""


@pytest.fixture(scope="module")
def srv(tmp_path_factory):
    s = Server(tmp_path_factory.mktemp("views"))
    yield s
    s.stop()


def check(page, where, seen, low=48):
    seen[where] = (page.evaluate(LOW_CONTRAST), page.evaluate(TARGETS, low))


def settle(page):
    """The office keeps a realtime stream open (no network idle): wait until the tab's content
    stops changing (loaded from the API)."""
    last = None
    for _ in range(40):
        now = page.evaluate("() => document.body.innerText.length + ':' + document.querySelectorAll('*').length")
        if now == last:
            return
        last = now
        page.wait_for_timeout(150)


def assert_clean(seen, size):
    bad = {k: v for k, v in seen.items() if v != ([], [])}
    assert bad == {}, (size, bad)


@pytest.mark.parametrize("w,h", [(1024, 768), (390, 844)])
def test_till_tables_kitchen_pickup_and_shift_views(browser, srv, w, h):
    ctx = browser.new_context(viewport={"width": w, "height": h})
    p = ctx.new_page()
    p.goto(f"{srv.base}/one/")
    p.wait_for_selector("#product-grid .product")
    if p.locator("#open-drawer").is_visible():
        open_drawer(p)
    seen = {}
    add(p, "Latte"); add(p, "Võileib"); wait_quote(p)            # a paid counter order -> a kitchen ticket
    p.click("#pay-button"); p.fill("#tender-input", "10,00"); p.click("#confirm-payment")
    expect(p.locator("#order-number")).to_be_visible()
    p.click("#next-customer")
    p.click('[data-mode="tables"]')
    p.locator("#table-grid .table-card", has_text="Laud 01").click()
    add(p, "Päevasupp"); wait_quote(p)                           # one free and one open table
    p.click('[data-mode="tables"]')
    check(p, "tables", seen)
    p.click('[data-mode="kitchen"]')
    expect(p.locator("#kds-grid .ticket").first).to_be_visible()
    check(p, "kitchen", seen)
    p.click('[data-mode="pickup"]')
    check(p, "pickup", seen)
    p.click('[data-mode="manager"]')
    expect(p.locator("#sales-list tr[data-sale]").first).to_be_visible()   # L15: measure the loaded list
    check(p, "shift", seen)
    assert_clean(seen, (w, h))
    ctx.close()


@pytest.mark.parametrize("w,h,touch", [(1280, 800, False), (1280, 800, True), (390, 844, False)])
def test_every_office_tab(browser, srv, w, h, touch):
    """48 px for a finger on any screen; a mouse on a wide screen has the tighter office (owner 28.12), 32 px or more."""
    ctx = browser.new_context(viewport={"width": w, "height": h}, has_touch=touch, is_mobile=touch)
    p = ctx.new_page()
    p.goto(f"{srv.base}/office/")
    p.wait_for_selector("#office-tab-recon")
    tabs = p.locator('[id^="office-tab-"]')
    ids = [tabs.nth(i).get_attribute("id") for i in range(tabs.count())]
    assert len(ids) >= 10, ids
    seen = {}
    for tab in ids:
        p.click(f"#{tab}")
        expect(p.locator(f"#{tab}")).to_have_attribute("aria-selected", "true")
        settle(p)
        check(p, tab, seen, 48 if touch or w < 981 else 32)
    assert_clean(seen, (w, h))
    ctx.close()
