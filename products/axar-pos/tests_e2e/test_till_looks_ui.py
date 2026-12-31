"""The till on the screens it is used on (#417, P4): what a measuring of buttons does not see. A sum, a heading and a name
are read at once, the order shows its lines, and the cashier is not told how the program was built."""

import os

import pytest
from playwright.sync_api import expect

from test_cashier_ui import add, open_drawer, wait_quote

SHOTS = os.environ.get("SHOTS")
ORDER = ["Kohv", "Cappuccino", "Mineraalvesi 0,5 l", "Kaneelisaiake", "Võileib"]

# Every word of a name on one line, or broken at a hyphen; sums and headings on one line and nothing over them.
BAD = """() => {
  const bad = [], box = (e) => e.getBoundingClientRect(), lines = (n, a, b) => { const r = document.createRange(); r.setStart(n, a); r.setEnd(n, b); return new Set([...r.getClientRects()].filter((x) => x.width > 0).map((x) => Math.round(x.top))).size; };
  for (const e of document.querySelectorAll('#basket-items .cart-name, #product-grid .product-name')) {
    if (!box(e).width) continue;
    const walk = document.createTreeWalker(e, NodeFilter.SHOW_TEXT);
    for (let n; (n = walk.nextNode());) for (const m of n.data.matchAll(/\\S+/g)) if (lines(n, m.index, m.index + m[0].length) > 1) bad.push(`word broken: ${m[0]} in ${e.textContent}`);
  }
  for (const id of ['total', 'subtotal', 'basket-title']) { const e = document.getElementById(id); if (box(e).width && lines(e.firstChild, 0, e.firstChild.length) > 1) bad.push(`two lines: ${id}`); if (e.scrollWidth > e.clientWidth + 1) bad.push(`cut: ${id}`); }
  for (const p of document.querySelectorAll('#basket-items .cart-price')) if (lines(p.firstChild, 0, p.firstChild.length) > 1) bad.push(`two lines: ${p.textContent}`);
  return bad; }"""
WHOLE = """() => { const b = document.getElementById('basket-items').getBoundingClientRect(); return [...document.querySelectorAll('#basket-items .cart-row')].filter((r) => { const x = r.getBoundingClientRect(); return x.top >= b.top - 1 && x.bottom <= b.bottom + 1; }).length; }"""


@pytest.mark.parametrize("w, h, seen", [(1024, 768, 4), (1280, 800, 4), (1920, 1080, 5), (820, 1180, 5), (768, 1024, 5), (390, 844, 0)])
def test_an_order_is_read_at_a_glance(browser, server, w, h, seen):
    ctx = browser.new_context(viewport={"width": w, "height": h})
    p = ctx.new_page()
    p.goto(f"{server.base}/one/")
    p.wait_for_selector("#product-grid .product")
    open_drawer(p)
    for name in ORDER:
        add(p, name, 1)
    wait_quote(p)
    p.evaluate("document.getElementById('basket-items').scrollTop = 0")
    if SHOTS:
        p.screenshot(path=f"{SHOTS}/till_{w}.png")
    if not seen:
        p.click("#mini-view")
    assert p.evaluate(BAD) == []
    if seen:
        assert p.evaluate(WHOLE) >= seen
    # The price of one is said when there are more of them.
    row = p.locator("#basket-items .cart-row", has_text="Kohv")
    expect(row.locator(".cart-detail")).to_be_hidden()
    row.get_by_role("button", name="Lisa").or_(row.locator("button", has_text="+")).first.click()
    expect(row.locator(".cart-detail")).to_have_text("2,50 € / tk")
    ctx.close()


def test_the_cashier_reads_no_words_of_the_program(phone, server):
    open_drawer(phone)
    for mode in ("express", "tables", "kitchen", "pickup", "manager"):
        phone.click(f'[data-mode="{mode}"]')
        expect(phone.locator(f'[data-mode="{mode}"]')).to_have_attribute("aria-current", "page")
        phone.wait_for_timeout(300)
        words = phone.locator("body").inner_text()
        assert not [x for x in ("RFC", "päis", "server", "API") if x in words], (mode, words)
        assert words.count("● DEMO") == 1
