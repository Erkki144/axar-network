"""UX gate UX-1 (#60, owner 15.12): on till/tablet screens the payment block never leaves the screen.

Found (docs/ux/2026-12-15-till): the whole till page scrolled as one. On 1280x800 Sularaha/Kaart sat at
778 px (below the 800 px screen) with two items; at 1024x768 the page jumped 198 px on the first tap.
Now the screen is a fixed-height shell: menu and basket scroll inside their panels; the drawer/server
status bar and the payment block stay. Checked with 1, 5 and 10 basket lines at four screen sizes."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from conftest import Server, _page
from test_cashier_ui import add, open_drawer, wait_quote

PRODUCTS = ["Kohv", "Päevasupp", "Latte", "Tee", "Võileib", "Cappuccino", "Kaneelisaiake", "Raamat", "Õunamahl",
            "Võicroissant"]
IN_VIEW = """(id) => { const r = document.getElementById(id).getBoundingClientRect();
  return r.height > 0 && r.top >= 0 && r.bottom <= innerHeight && r.left >= 0 && r.right <= innerWidth; }"""


@pytest.fixture(scope="module")
def srv(tmp_path_factory):
    s = Server(tmp_path_factory.mktemp("layout"))
    yield s
    s.stop()


@pytest.mark.parametrize("w,h", [(1024, 768), (1280, 800), (1366, 768), (1920, 1080), (768, 1024), (800, 1280)])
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
    # the basket scrolls inside its panel, the menu inside its own; the status bar stays. On the tall tablet all ten lines are seen at once.
    scrolls, seen = p.evaluate("""() => { const b = document.getElementById('basket-items'), box = b.getBoundingClientRect(), rows = [...b.children];
      return [b.scrollHeight > b.clientHeight, rows.filter((x) => { const r = x.getBoundingClientRect(); return r.height > 0 && r.top >= box.top - 1 && r.bottom <= box.bottom + 1; }).length]; }""")
    assert (scrolls, seen) == (False, 10) if (w, h) == (800, 1280) else scrolls, (w, h, seen)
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


@pytest.mark.parametrize("w,h,rows", [(1024, 768, 3), (1366, 768, 3), (1280, 800, 3)])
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


GEOM = """() => [...document.querySelectorAll('#basket-items .cart-row')].map((row) => {
  const box = (s) => { const e = row.querySelector(s); if (!e) return null; const r = e.getBoundingClientRect();
    return { top: Math.round(r.top), bottom: Math.round(r.bottom), left: Math.round(r.left), right: Math.round(r.right) }; };
  return { name: row.querySelector('.cart-name').textContent, h: Math.round(row.getBoundingClientRect().height),
           one: row.querySelector('.cart-body').classList.contains('one-action'), acts: box('.cart-actions'),
           ctr: box('.cart-controls'), body: box('.cart-body'), n: row.querySelectorAll('.cart-actions button').length }; })"""


def _till(browser, srv, w, h):
    ctx = browser.new_context(viewport={"width": w, "height": h})
    p = ctx.new_page()
    p.goto(f"{srv.base}/one/")
    p.wait_for_selector("#product-grid .product")
    if p.locator("#open-drawer").is_visible():
        open_drawer(p)
    return ctx, p


@pytest.mark.parametrize("w,h", [(1024, 768), (1366, 768), (1920, 1080)])
def test_a_single_line_action_shares_the_quantity_row(browser, srv, w, h):
    """UX-1c: in quick sale "✎ Märkus" sat on a row of its own (line 117 px high). Now it sits left of
    the quantity buttons on the same row: the line is <=105 px, nothing overlaps, every target >=48 px."""
    ctx, p = _till(browser, srv, w, h)
    for name in PRODUCTS[:3]:
        p.locator(f'#product-grid button[aria-label^="Lisa ostukorvi: {name},"]').click()
    expect(p.locator("#basket-count")).to_have_text("3")
    for g in p.evaluate(GEOM):
        assert g["one"] and g["n"] == 1, g
        a, c = g["acts"], g["ctr"]
        assert abs(a["top"] - c["top"]) <= 2, g            # same row
        assert a["right"] <= c["left"], g                  # side by side, no overlap
        assert c["right"] <= g["body"]["right"] + 1, g     # nothing spills out of the line
        assert g["h"] <= 105, g
    p.locator(".note-btn").first.click()                   # the moved button still works
    expect(p.locator("#dialog-title")).to_have_text("Märkus köögile")
    ctx.close()


def test_several_line_actions_still_wrap_under_the_quantity(browser, srv):
    """A table bill line has note, course and discount: those keep their own row under the quantity
    buttons (they do not fit beside them), so nothing is squeezed or hidden."""
    ctx, p = _till(browser, srv, 1024, 768)
    p.click('[data-mode="tables"]')
    p.locator("#table-grid .table-card", has_text="Laud 02").click()
    add(p, "Päevasupp", 1)
    wait_quote(p)
    expect(p.locator("#basket-items .cart-row .discount-btn")).to_be_visible()
    (g,) = p.evaluate(GEOM)
    assert g["n"] >= 2 and not g["one"], g
    assert g["acts"]["top"] >= g["ctr"]["bottom"], g
    ctx.close()


def test_a_narrow_line_wraps_the_action_under(browser, srv):
    """Where the line is too narrow for the button and the quantity side by side, the button wraps
    under as before (container query), instead of overflowing the basket."""
    ctx, p = _till(browser, srv, 1024, 768)
    p.locator('#product-grid button[aria-label^="Lisa ostukorvi: Kohv,"]').click()
    expect(p.locator("#basket-items .cart-row")).to_have_count(1)    # drawn when the press is over (F75)
    p.evaluate("""() => { const s = new CSSStyleSheet();          // a <style> tag is refused by the page itself (F78)
      s.replaceSync('.checkout{width:260px;max-width:260px}.app-shell{grid-template-columns:96px minmax(0,1fr) 260px}');
      document.adoptedStyleSheets = [s]; }""")
    (g,) = p.evaluate(GEOM)
    assert g["body"]["right"] - g["body"]["left"] < 214, g   # really narrower than the side-by-side need
    assert g["one"] and g["acts"]["top"] >= g["ctr"]["bottom"], g
    assert g["acts"]["right"] <= g["body"]["right"] + 1, g
    ctx.close()


@pytest.mark.parametrize("w,h", [(1024, 768), (768, 1024)])
def test_a_table_order_shows_its_lines_beside_the_pay_buttons(browser, srv, w, h):
    """30.12: one and a half lines of a table's order were in sight on a 1024 x 768 till, each three rows high; on an upright
    tablet the order stood under the whole menu."""
    ctx = browser.new_context(viewport={"width": w, "height": h}, has_touch=True)
    p = ctx.new_page()
    p.goto(f"{srv.base}/one/")
    p.wait_for_selector("#product-grid .product")
    if p.locator("#open-drawer").is_visible():
        open_drawer(p)
    p.click('[data-mode="tables"]')
    p.locator("#table-grid .table-card.state-free, #table-grid .table-card", has_text="Vaba").first.click()
    for name in ("Kohv", "Latte", "Päevasupp"):
        add(p, name)
    wait_quote(p)
    p.evaluate("document.getElementById('basket-items').scrollTo(0, 0)")
    pays, whole = p.evaluate("""() => { const foot = document.querySelector('.basket-footer').getBoundingClientRect().top;
        return [foot, [...document.querySelectorAll('#basket-items .cart-row')].filter((r) => r.getBoundingClientRect().bottom <= foot + 1).length]; }""")
    assert whole >= 2, (pays, whole)
    for one in p.locator("#basket-items .cart-actions").all():             # note, course and discount on one line
        assert len({round(b.bounding_box()["y"]) for b in one.locator("button").all()}) == 1
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert p.evaluate("document.querySelector('.topbar').scrollWidth <= document.querySelector('.topbar').clientWidth")
    ctx.close()


@pytest.mark.parametrize("width", [360, 390, 412])
@pytest.mark.parametrize("locked_in", [False, True], ids=["demo", "signed-in"])
def test_the_whole_heading_fits_a_phone(browser, server, width, locked_in):
    """30.12: before the drawer was opened the help button was cut off at the edge of the screen."""
    p = _page(browser, server, width, 800)
    expect(p.locator("#open-drawer")).to_be_visible()
    if locked_in:                                                  # what a signed-in cashier has there
        p.evaluate("""() => { document.getElementById('lock-top').hidden = false;
          const pill = document.getElementById('mode-pill'); pill.textContent = '● kassapidaja'; pill.classList.add('role'); }""")
    cut = p.evaluate("""() => [...document.querySelectorAll('.topbar button, .topbar .demo-pill, .topbar strong')]
      .filter((e) => e.getClientRects().length)
      .map((e) => [e.id, Math.round(e.getBoundingClientRect().left), Math.round(e.getBoundingClientRect().right)])
      .filter(([, l, r]) => l < 0 || r > innerWidth)""")
    assert cut == []
    assert p.locator("#location-name").evaluate("e => e.clientWidth") >= 60          # the name of the place can be told apart
    p.context.close()
