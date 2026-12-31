"""Every form of the office looks and fills alike (owner 26.12: harmonious and easy to fill). Each area is opened,
with its folded forms, on a computer and on a phone, and every box is measured: it says what it is also when it is
filled, a finger hits it, an iPhone does not zoom into it, and the page does not move sideways."""

from __future__ import annotations

import os

from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_stock_forms_ui import add_goods, tab

MEASURE = """() => {
  document.querySelectorAll('details').forEach((d) => { d.open = true; });
  const seen = (e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const bad = [];
  const mouse = matchMedia('(min-width: 981px) and (hover: hover) and (pointer: fine)').matches;
  const least = mouse ? 40 : 44; const letters = mouse ? 14 : 16;
  const say = (e, what) => bad.push(`${e.id || e.className || e.tagName}: ${what}`);
  if (document.documentElement.scrollWidth > innerWidth) bad.push(`page: ${document.documentElement.scrollWidth} > ${innerWidth}`);
  for (const e of document.querySelectorAll('input:not([type=checkbox]):not([type=radio]), select, textarea')) {
    if (!seen(e)) continue;
    const h = Math.round(e.getBoundingClientRect().height);
    if (h < least || (h > 60 && e.tagName !== 'TEXTAREA')) say(e, `height ${h}`);
    if (parseFloat(getComputedStyle(e).fontSize) < letters) say(e, `letters ${getComputedStyle(e).fontSize}`);
    const words = [...(e.labels || [])].map((x) => x.querySelector('span')?.textContent.trim() || '').join('');
    if (e.closest('td')?.dataset.label && e.getAttribute('aria-label')) continue;      // in a list the column says it
    // a unit beside its quantity, and a price list under its place, are named for a screen reader only
    if (!words && !(e.tagName === 'SELECT' && e.getAttribute('aria-label'))) say(e, 'no words over it');
  }
  for (const e of document.querySelectorAll('summary')) {
    if (seen(e) && (e.getBoundingClientRect().height < least || getComputedStyle(e).borderTopWidth === '0px')) say(e, `"${e.textContent}" does not look like a button`);
  }
  // F110: no value of a list is lost on a phone, and where the header is folded away each value carries its column's name
  for (const t of document.querySelectorAll('.office-main table')) {
    const head = t.tHead && [...t.tHead.rows[0].cells].map((x) => x.textContent);
    const folded = head && t.tHead.getBoundingClientRect().width < 2;
    for (const tr of t.tBodies[0]?.rows || []) {
      if (!seen(tr)) continue;
      [...tr.cells].forEach((c, i) => {
        if (!c.textContent.trim() && !c.children.length) return;
        if (!seen(c)) say(t, `column ${i + 1} "${head?.[i] || ''}" is hidden`);
        else if (folded && c.colSpan === 1 && head[i] && c.dataset.label !== head[i]) say(t, `column ${i + 1} has no name`);
      });
    }
  }
  return bad;
}"""


def test_every_form_of_the_office_is_filled_the_same_way(page):  # noqa: F811
    p, wrong = page, []

    def look(name):
        for width, height in ((1280, 900), (390, 844)):
            p.set_viewport_size({"width": width, "height": height})
            wrong.extend(f"{name} {width}: {x}" for x in p.evaluate(MEASURE))
            if os.environ.get("AXAR_SHOTS"):
                p.screenshot(path=f"{os.environ['AXAR_SHOTS']}/{name}-{width}.png", full_page=True)
        p.set_viewport_size({"width": 1280, "height": 900})

    def settled():                                                    # the live stream never lets the network go quiet
        p.wait_for_timeout(100)
        expect(p.locator(".office-main")).not_to_contain_text("Laadin")

    open_inventory(p)
    add_goods(p, "Jahu", "Kartul")
    for name in [b.get_attribute("data-tab") for b in p.locator("[data-tab]").all()]:
        tab(p, name)
        settled()
        look(f"ladu-{name}")
        if name == "invoices":
            p.click("#new-invoice")
            line = p.locator(".inv-line").first
            line.locator(".inv-item").select_option(label="Jahu (kg)")
            line.locator(".inv-qty").fill("10")
            look("ladu-ostuarve")
        elif name == "stock":
            p.click("#ord-open")
            p.click("#ord-levels")
            p.get_by_label("Jahu: telli, kui alla (kg)").fill("5")
            look("ladu-miinimumid")
            p.click("#lvl-save")
            expect(p.locator("#lvl-msg")).to_contain_text("Salvestatud")
            p.click("#lvl-back")
            expect(p.locator(".ord-group")).to_have_count(1)
            look("ladu-tellimine")
        elif name == "production":
            p.select_option("#prod-item", label="Jahu (kg)")
            p.wait_for_selector("#prod-lines .inv-item")
            look("ladu-partii")
        elif name == "items":
            p.click("tr[data-item='1001'] .item-edit-open")
            look("ladu-kaup")
            p.click("#item-edit-cancel")
    p.click("#office-tab-today")
    names = [b.get_attribute("id") for b in p.locator("[id^=office-tab-]").all()]
    assert len(names) >= 14
    for name in names:
        p.click(f"#{name}")
        settled()
        look(name)
    assert wrong == [], "\n".join(wrong)
