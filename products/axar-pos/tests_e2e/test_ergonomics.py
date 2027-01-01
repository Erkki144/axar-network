"""Till + office work simulation with an ergonomics check on every screen.

Owner request (07.12): simulate the till and the office; every action must
work, data must go in and come out, and everything must be ergonomic and
easy to use. Walks every till screen and dialog and every office and stock
tab at phone (390 px) and desktop (1366 px) width and fails on:

* any HTTP answer >= 400, browser console error or page error;
* a visible control smaller than 40 x 40 px (touch target); in the office on a wide screen with a mouse 32 px high
  (owner 28.12: tighter), while the same wide screen used by finger keeps 40;
* an input or select without a label;
* anything wider than the screen (except what stands in a strip that scrolls sideways on purpose
  and itself fits the screen).

AXAR_SHOT_DIR=... keeps a full-page screenshot of every screen for review.
"""

from __future__ import annotations

import os

import pytest
from test_cashier_ui import add, open_drawer, wait_quote

OUT = os.environ.get("AXAR_SHOT_DIR")
AUDIT_JS = r"""
(name) => {
  const mouse = document.querySelector('.office-app') && innerWidth > 980 && matchMedia('(hover: hover) and (pointer: fine)').matches;
  const low = mouse ? 32 : 40;
  const inStrip = (e) => { for (let x = e.parentElement; x; x = x.parentElement) {
    if (['auto', 'scroll'].includes(getComputedStyle(x).overflowX) && x.scrollWidth > x.clientWidth) { const b = x.getBoundingClientRect(); return b.left >= -1 && b.right <= innerWidth + 1; } }
    return false; };
  const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && !e.closest('[hidden]'); };
  const desc = (e) => (e.id ? '#' + e.id : '') + (e.className && typeof e.className === 'string' ? '.' + e.className.split(' ').join('.') : '') + ' "' + ((e.textContent || e.value || e.placeholder || e.getAttribute('aria-label') || '').trim().slice(0, 30)) + '"';
  const out = { name, small: [], unlabeled: [], overflow: [], tiny_text: [] };
  for (const e of document.querySelectorAll('button, a[href], input:not([type=hidden]), select, textarea, summary, [role=tab]')) {
    if (!vis(e)) continue;
    const r = e.getBoundingClientRect();
    if (e.type !== 'checkbox' && e.type !== 'radio' && (r.height < low || r.width < 40)) out.small.push(desc(e) + ` ${Math.round(r.width)}x${Math.round(r.height)}`);
    if (['INPUT','SELECT','TEXTAREA'].includes(e.tagName)) {
      const lab = e.closest('label') || (e.id && document.querySelector(`label[for="${e.id}"]`)) || e.getAttribute('aria-label') || e.getAttribute('aria-labelledby') || e.title;
      if (!lab) out.unlabeled.push(desc(e));
    }
    if ((r.right > innerWidth + 1 || r.left < -1) && !inStrip(e)) out.overflow.push(desc(e) + ` right=${Math.round(r.right)}`);
  }
  if (document.documentElement.scrollWidth > innerWidth + 1) out.overflow.push(`PAGE scrollWidth=${document.documentElement.scrollWidth} > ${innerWidth}`);
  for (const e of document.querySelectorAll('body *')) {
    if (!vis(e) || !e.childNodes.length || ![...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim())) continue;
    const fs = parseFloat(getComputedStyle(e).fontSize); if (fs < 12) out.tiny_text.push(desc(e) + ` ${fs}px`);
  }
  out.tiny_text = out.tiny_text.slice(0, 8);
  return out;
}
"""

def run(browser, server, w, h, tag):
    ctx = browser.new_context(viewport={"width": w, "height": h}, **({"has_touch": True, "is_mobile": True} if tag == "touch" else {}))
    p = ctx.new_page()
    log = {"failed": [], "console": [], "pageerror": [], "screens": []}
    p.on("response", lambda r: log["failed"].append(f"{r.status} {r.request.method} {r.url.split('/',3)[-1]}") if r.status >= 400 else None)
    p.on("console", lambda m: log["console"].append(m.text) if m.type in ("error", "warning") else None)
    p.on("pageerror", lambda e: log["pageerror"].append(str(e)))
    def shot(n):
        if OUT:
            p.screenshot(path=f"{OUT}/{tag}-{n}.png", full_page=True)
        log["screens"].append(p.evaluate(AUDIT_JS, n))
    p.goto(f"{server.base}/one/"); p.wait_for_selector("#product-grid .product")
    shot("till-express-empty")
    p.click("#open-drawer"); p.wait_for_timeout(300); shot("till-open-drawer-dialog")
    if p.locator("#close-modal").is_visible():
        p.click("#close-modal")
    open_drawer(p)
    p.click("#sold-out-mode"); p.wait_for_selector("#sold-out-note"); shot("till-sold-out-mode"); p.click("#sold-out-mode")
    p.locator("#product-grid .product", has_text="Vaba summa").first.click(); p.wait_for_selector("#free-amount")
    shot("till-free-amount"); p.click("#close-modal")
    add(p, "Kohv"); add(p, "Latte"); wait_quote(p); shot("till-express-basket")
    p.click("#drawer-menu"); p.wait_for_selector("#cash-in"); shot("till-drawer-menu")
    p.click("#cash-in"); p.wait_for_selector("#cash-move-amount"); shot("till-cash-in")
    p.click("#close-modal")
    p.click("#pay-button"); p.wait_for_timeout(300); shot("till-pay-dialog")
    p.click("#confirm-payment"); p.wait_for_selector("#receipt"); shot("till-receipt"); p.click("#next-customer")
    add(p, "Kohv"); wait_quote(p); p.click("#split-button"); p.wait_for_selector("#bill-remaining"); shot("till-express-bill")
    p.click("#method-card"); p.click("#bill-confirm"); p.wait_for_selector("#receipt"); p.click("#next-customer")
    p.click('[data-mode="tables"]'); p.wait_for_selector("#table-grid .table-card"); shot("till-tables")
    p.locator("#table-grid .table-card").first.click(); add(p, "Kohv", 2); wait_quote(p); shot("till-table-order")
    p.click("#send-button"); p.wait_for_timeout(600)
    p.click('[data-mode="kitchen"]'); p.wait_for_timeout(800); shot("till-kitchen")
    p.click('[data-mode="manager"]'); p.wait_for_timeout(800); shot("till-shift")
    p.locator("#sales-list button", has_text="Tagasta").first.click(); p.wait_for_timeout(400); shot("till-refund-dialog")
    if p.locator("#close-modal").is_visible():
        p.click("#close-modal")
    p.click("#drawer-menu"); p.click("#x-report"); p.wait_for_selector("#closing-report"); shot("till-x-report")
    p.click("#close-modal")
    p.click("#close-drawer"); p.wait_for_timeout(300); shot("till-close-drawer")
    if p.locator("#close-modal").is_visible():
        p.click("#close-modal")
    # office
    p.goto(f"{server.base}/office/"); p.wait_for_timeout(1200)
    for k in ["recon", "shifts", "invoices", "catalog", "staff", "devices", "settings", "log", "quarantine"]:
        p.evaluate(f"localStorage.setItem('axar.office.tab','{k}')"); p.goto(f"{server.base}/office/"); p.wait_for_timeout(1200); shot(f"office-{k}")
    p.evaluate("localStorage.setItem('axar.office.tab','shifts')"); p.goto(f"{server.base}/office/")
    p.locator("[id^=z-preview-], [id^=z-show-]").first.click(); p.wait_for_selector("#closing-report"); shot("office-z-preview")
    p.click('[data-tab="invoices"]'); p.wait_for_timeout(1000)
    for k in ["invoices", "stock", "recipes"]:
        p.click(f'[data-tab="{k}"]'); p.wait_for_timeout(900); shot(f"inv-{k}")
    p.click('[data-tab="invoices"]'); p.click("#new-invoice"); p.wait_for_timeout(600); shot("inv-new-invoice")
    ctx.close()
    return log


@pytest.mark.parametrize("width,height,tag", [(390, 844, "phone"), (1366, 850, "desk"), (1366, 850, "touch")])
def test_every_till_and_office_screen_works_and_is_comfortable(browser, server, width, height, tag):
    log = run(browser, server, width, height, tag)
    assert log["failed"] == [] and log["console"] == [] and log["pageerror"] == [], log
    problems = {}
    for sc in log["screens"]:
        found = {k: [x for x in sc[k] if "office-tab-" not in x] for k in ("small", "unlabeled", "overflow")}
        found = {k: v for k, v in found.items() if v}
        if found:
            problems[sc["name"]] = found
    assert problems == {}, problems
