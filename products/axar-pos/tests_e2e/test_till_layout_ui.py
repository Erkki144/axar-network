"""UX gate UX-1 (#60, owner 15.12): on till/tablet screens the payment block never leaves the screen.

Found (docs/ux/2026-12-15-till): the whole till page scrolled as one. On 1280x800 Sularaha/Kaart sat at
778 px (below the 800 px screen) with two items; at 1024x768 the page jumped 198 px on the first tap.
Now the screen is a fixed-height shell: menu and basket scroll inside their panels; the drawer/server
status bar and the payment block stay. Checked with 1, 5 and 10 basket lines at four screen sizes."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from conftest import Server
from test_cashier_ui import open_drawer

PRODUCTS = ["Kohv", "Päevasupp", "Latte", "Tee", "Võileib", "Cappuccino", "Kaneelisaiake", "Raamat", "Õunamahl",
            "Võicroissant"]
IN_VIEW = """(id) => { const r = document.getElementById(id).getBoundingClientRect();
  return r.height > 0 && r.top >= 0 && r.bottom <= innerHeight && r.left >= 0 && r.right <= innerWidth; }"""


@pytest.fixture(scope="module")
def srv(tmp_path_factory):
    s = Server(tmp_path_factory.mktemp("layout"))
    yield s
    s.stop()


@pytest.mark.parametrize("w,h", [(1024, 768), (1280, 800), (1366, 768), (1920, 1080)])
def test_payment_block_and_status_stay_on_screen(browser, srv, w, h):
    ctx = browser.new_context(viewport={"width": w, "height": h})
    p = ctx.new_page()
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.goto(f"{srv.base}/one/")
    p.wait_for_selector("#product-grid .product")
    if p.locator("#open-drawer").is_visible():
        open_drawer(p)
    for n, name in enumerate(PRODUCTS, start=1):
        p.locator(f'#product-grid button[aria-label^="Lisa ostukorvi: {name},"]').click()
        if n in (1, 5, 10):
            expect(p.locator("#basket-count")).to_have_text(str(n))
            expect(p.locator("#pay-button")).to_be_enabled()
            assert p.evaluate("[scrollY, document.documentElement.scrollHeight - innerHeight]") == [0, 0], n
            for el in ("pay-button", "card-button", "total", "drawer-status"):
                assert p.evaluate(IN_VIEW, el), (w, h, n, el)
    # the basket scrolls inside its panel, the menu inside its own; the status bar stays
    assert p.evaluate("(() => { const b = document.getElementById('basket-items'); return b.scrollHeight > b.clientHeight; })()")
    p.evaluate("document.getElementById('main-area').scrollTo(0, 99999)")
    assert p.evaluate(IN_VIEW, "drawer-status") and p.evaluate(IN_VIEW, "pay-button")
    p.locator("#pay-button").click()                                    # still a working payment, not a picture
    expect(p.locator("#modal")).to_be_visible()
    assert errors == []
    ctx.close()


def test_phone_keeps_the_sticky_pay_bar(browser, srv):
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True)
    p = ctx.new_page()
    p.goto(f"{srv.base}/one/")
    p.wait_for_selector("#product-grid .product")
    p.locator('#product-grid button[aria-label^="Lisa ostukorvi: Kohv,"]').click()
    expect(p.locator("#mini-cart")).to_be_visible()
    assert p.evaluate(IN_VIEW, "mini-cart")
    ctx.close()


@pytest.mark.parametrize("w,h,rows", [(1024, 768, 2), (1366, 768, 2), (1280, 800, 3)])
def test_short_screens_show_basket_lines_and_keep_touch_targets(browser, srv, w, h, rows):
    """UX-1b: on a short till screen the payment block is tighter (was 455 px high, one basket line
    visible at 1024x768) - but no button gets smaller than 48 px."""
    ctx = browser.new_context(viewport={"width": w, "height": h})
    p = ctx.new_page()
    p.goto(f"{srv.base}/one/")
    p.wait_for_selector("#product-grid .product")
    if p.locator("#open-drawer").is_visible():
        open_drawer(p)
    for name in PRODUCTS[:6]:
        p.locator(f'#product-grid button[aria-label^="Lisa ostukorvi: {name},"]').click()
    expect(p.locator("#basket-count")).to_have_text("6")
    m = p.evaluate("""() => { const bi = document.getElementById('basket-items'); const c = bi.getBoundingClientRect();
      const full = [...bi.querySelectorAll('.cart-row')].filter((x) => { const r = x.getBoundingClientRect();
        return r.top >= c.top - 1 && r.bottom <= c.bottom + 1; }).length;
      const small = [...document.querySelectorAll('#checkout-panel button')].filter((b) => b.offsetParent)
        .map((b) => { const r = b.getBoundingClientRect(); return [b.id || b.className, Math.round(r.height)]; })
        .filter(([, hgt]) => hgt < 48);
      return { full, small, footer: Math.round(document.querySelector('.basket-footer').getBoundingClientRect().height) }; }""")
    assert m["full"] >= rows, m
    assert m["small"] == [], m
    assert m["footer"] <= 380, m
    for el in ("pay-button", "card-button", "total"):
        assert p.evaluate(IN_VIEW, el), (w, h, el)
    ctx.close()
