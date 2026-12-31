"""UX gate UX-2 (#60, owner 15.12): the till sale view meets WCAG 2.2 AA text contrast and every
control is at least 48 x 48 CSS px.

Found (docs/ux/2026-12-15-till): 17 text styles at 2.15-4.11:1 (prices, basket totals, the
"Simuleeritud maksed" note, captions; 10-13 px); "Ava kassa" 44 px, search 46 px, "Märgi otsas"
46 px high. Checked empty, with a basket and with the pay dialog open, on a till, a tablet and a phone."""

from __future__ import annotations

import pytest

from conftest import Server
from test_cashier_ui import open_drawer

# Text needs 4.5:1 (3:1 from 24 px, or 18.66 px bold). Decoration (aria-hidden) and disabled
# controls are exempt (WCAG 1.4.3). Opacity of ancestors is applied to the text colour.
LOW_CONTRAST = r"""() => {
  const vis = (e) => { const r = e.getBoundingClientRect(); const cs = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none'
      && !e.closest('[hidden]') && !e.closest('[aria-hidden=true]')
      && !e.closest('.office-said:not(.shown)'); };      // the office's last word stays for a screen reader, seen by nobody
  const rgb = (s) => { const m = s.match(/[\d.]+/g); return m ? m.map(Number) : [0, 0, 0, 0]; };
  const lum = ([r, g, b]) => { const f = (c) => { c /= 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
  const bgOf = (e) => { for (let n = e; n; n = n.parentElement) { const c = rgb(getComputedStyle(n).backgroundColor);
    if ((c[3] ?? 1) > 0.5) return c; } return [255, 255, 255]; };
  const bad = [];
  for (const e of document.querySelectorAll('body *')) {
    if (!vis(e) || e.closest('button:disabled') || ![...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim())) continue;
    const cs = getComputedStyle(e); const bg = bgOf(e); const c = rgb(cs.color); const a = c[3] ?? 1;
    let op = 1; for (let n = e; n; n = n.parentElement) op *= parseFloat(getComputedStyle(n).opacity);
    const fg = [0, 1, 2].map((i) => { const v = c[i] * a + bg[i] * (1 - a); return v * op + bg[i] * (1 - op); });
    const [x, y] = [lum(fg), lum(bg)]; const ratio = (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
    const px = parseFloat(cs.fontSize); const large = px >= 24 || (px >= 18.66 && parseInt(cs.fontWeight) >= 700);
    if (ratio < (large ? 3 : 4.5) - 1e-9) bad.push(`${e.textContent.trim().slice(0, 30)} ${ratio.toFixed(2)}:1 ${px}px`);
  }
  return bad; }"""
SMALL_TARGETS = r"""() => [...document.querySelectorAll('button, [role=button], a[href], input:not([type=hidden]), select, textarea')]
  .filter((e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && !e.closest('[hidden]')
    && getComputedStyle(e).visibility !== 'hidden'; })
  .map((e) => { const r = e.getBoundingClientRect();
    return [(e.getAttribute('aria-label') || e.textContent || e.id).trim().slice(0, 30), Math.round(r.width), Math.round(r.height)]; })
  .filter(([, w, h]) => w < 48 || h < 48)"""


@pytest.fixture(scope="module")
def srv(tmp_path_factory):
    s = Server(tmp_path_factory.mktemp("contrast"))
    yield s
    s.stop()


@pytest.mark.parametrize("w,h", [(1024, 768), (1920, 1080), (390, 844)])
def test_sale_view_text_contrast_and_touch_targets(browser, srv, w, h):
    ctx = browser.new_context(viewport={"width": w, "height": h})
    p = ctx.new_page()
    p.goto(f"{srv.base}/one/")
    p.wait_for_selector("#product-grid .product")
    seen = {}
    seen["first view"] = (p.evaluate(LOW_CONTRAST), p.evaluate(SMALL_TARGETS))
    if p.locator("#open-drawer").is_visible():
        open_drawer(p)
    seen["empty basket"] = (p.evaluate(LOW_CONTRAST), p.evaluate(SMALL_TARGETS))
    for name in ("Kohv", "Päevasupp"):
        p.locator(f'#product-grid button[aria-label^="Lisa ostukorvi: {name},"]').click()
    p.wait_for_selector("#basket-items .cart-row .cart-price:not(:text('…'))")
    seen["basket"] = (p.evaluate(LOW_CONTRAST), p.evaluate(SMALL_TARGETS))
    p.locator("#pay-button").click()
    p.wait_for_selector("#modal:not([hidden])")
    seen["pay dialog"] = (p.evaluate(LOW_CONTRAST), [])   # the dialog's own targets: test_cashier_ui
    for state, (low, small) in seen.items():
        assert low == [], (w, h, state, low)
        assert small == [], (w, h, state, small)
    ctx.close()
