"""Lists of the office (owner 28.12): in groups, ordered by a press on a column, found by product or by what it is made of.

Three goods in two groups; two menu products made of them; a stock list, a recipe list and a product list.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_stocktake_ui import call

STATIC = Path(__file__).resolve().parents[1] / "axar_pos/static"


def shot(p, name):
    if os.environ.get("AXAR_SHOTS"):
        p.wait_for_timeout(200)
        p.screenshot(path=f"{os.environ['AXAR_SHOTS']}/{name}-{p.viewport_size['width']}.png", full_page=p.viewport_size["width"] < 600)


@pytest.fixture(params=[(1280, 800), (390, 844)], ids=["computer", "phone"])
def lists(page, request):  # noqa: F811
    p, srv = page, page.srv
    loc = call(srv, "GET", "/api/v1/admin/locations")["locations"][0]["id"]
    whs = call(srv, "GET", "/api/v1/inventory/warehouses")
    wh = next((w for w in whs if w["location_id"] == loc and w["is_default"]), None) or call(
        srv, "POST", "/api/v1/inventory/warehouses", {"location_id": loc, "code": "W1", "name": "Kohviku ladu", "is_default": True})
    dry = call(srv, "POST", "/api/v1/inventory/item-groups", {"name": "Kuivained", "parent_id": None})["id"]
    dairy = call(srv, "POST", "/api/v1/inventory/item-groups", {"name": "Piimatooted", "parent_id": None})["id"]

    def goods(sku, name, group, kind="ingredient"):
        return call(srv, "POST", "/api/v1/inventory/items", {"sku": sku, "name": name, "kind": kind, "uom": "kg", "group_id": group})["id"]
    p.flour, p.sugar, p.milk, p.salt = goods("G1", "Jahu", dry), goods("G2", "Suhkur", dry), goods("G3", "Piim", dairy), goods("G4", "Meresool", None)
    p.dough = goods("G5", "Pitsatainas", None, "finished")
    sup = call(srv, "POST", "/api/v1/inventory/suppliers", {"code": "HULGI", "name": "Hulgi OÜ"})["id"]
    doc = call(srv, "POST", "/api/v1/inventory/documents", {
        "supplier_id": sup, "doc_type": "delivery_note", "doc_no": "H-1", "doc_date": "2026-03-09", "warehouse_id": wh["id"],
        "freight_cents": 0, "matches_document_id": None, "lines": [
            {"item_id": i, "qty_micro": q * 1_000_000, "net_cents": c, "vat_rate_bp": 2400}
            for i, q, c in ((p.flour, 100, 9000), (p.sugar, 9, 1100), (p.milk, 20, 120000), (p.salt, 2, 50))]})
    call(srv, "POST", f"/api/v1/inventory/documents/{doc['id']}/post")
    p.set_viewport_size({"width": request.param[0], "height": request.param[1]})
    open_inventory(p)
    return p


def names(p, table):
    """The rows in sight, group headings in brackets."""
    return p.evaluate("""t => [...document.querySelectorAll(`${t} > tbody > tr`)].filter(r => r.getClientRects().length).map(r =>
        r.classList.contains('list-group') ? `[${r.innerText.replace(/\\s+/g, ' ').trim()}]` : r.cells[0].innerText.trim())""", table)


def order(p, table, column, way):
    """A press on the column's name; on a phone, where a row is a card, the box says the same."""
    if p.viewport_size["width"] > 640:
        p.locator(f"{table} .list-by", has_text=column).click()
    else:
        p.locator(f"{table} .list-order").select_option(f"{column}|{way}")


def test_the_stock_stands_in_its_groups_and_is_ordered_by_any_column(lists):
    p, t = lists, ".inv-stock"
    p.click('[data-tab="stock"]')
    expect(p.locator(t)).to_be_visible()
    assert names(p, t) == ["[Kuivained 2]", "Jahu", "Suhkur", "[Piimatooted 1]", "Piim", "[Rühmata 1]", "Meresool"]
    shot(p, "laoseis")
    p.locator(".list-group-name", has_text="Kuivained").click()
    assert names(p, t) == ["[Kuivained 2]", "[Piimatooted 1]", "Piim", "[Rühmata 1]", "Meresool"]
    p.locator(".list-together").uncheck()                                  # all goods against each other
    order(p, t, "Väärtus", -1)
    assert names(p, t) == ["Piim", "Jahu", "Suhkur", "Meresool"]            # 1200 € before 90 €, by number and not by letters
    order(p, t, "Väärtus", 1)
    assert names(p, t) == ["Meresool", "Suhkur", "Jahu", "Piim"]
    p.fill(".list-find", "su")
    assert names(p, t) == ["Suhkur"]
    p.click('[data-tab="items"]')
    p.click('[data-tab="stock"]')                                          # drawn again: what was chosen stays
    expect(p.locator(".list-find")).to_have_value("su")
    p.fill(".list-find", "zzz")
    expect(p.locator(".list-none")).to_be_visible()
    p.fill(".list-find", "")
    assert names(p, t) == ["Meresool", "Suhkur", "Jahu", "Piim"]
    p.locator(".list-in").select_option("Kuivained")
    assert names(p, t) == ["Suhkur", "Jahu"]
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_recipes_stand_in_the_menus_groups_and_are_found_by_what_they_are_made_of(lists):
    p = lists
    offers = call(p.srv, "GET", "/api/v1/inventory/offers")
    first, second = [o for o in offers if o["stock_mode"] == "none"][:2]
    assert call(p.srv, "POST", "/api/v1/inventory/recipes", {"product_id": first["id"], "valid_from": "2026-01-01", "lines": [
        {"item_id": p.flour, "qty_micro": 200_000}]})
    p.reload()
    open_inventory(p)
    p.click('[data-tab="recipes"]')
    menu = {o["group"] for o in offers}
    assert len(menu) > 1
    for g in menu:
        expect(p.locator(f'.inv-offer-list [data-group="{g or "Rühmata"}"]')).to_have_count(1)
    shot(p, "retseptid")
    p.fill("#rec-q", "jahu")                                               # which products take flour
    expect(p.locator(".inv-offer")).to_have_count(1)
    expect(p.locator(".inv-offer")).to_contain_text(first["name"])
    expect(p.locator(".inv-offer")).to_contain_text("Jahu")
    p.fill("#rec-q", "")
    p.locator('.list-mode[data-mode="recipe"]').click()
    expect(p.locator(".inv-offer:not(.inv-made)")).to_have_count(len([o for o in offers if o["stock_mode"] == "recipe"]) + 1)
    p.locator('.list-mode[data-mode="none"]').click()
    expect(p.locator(f'.inv-offer[data-offer="{first["name"]}"]')).to_have_count(0)
    p.locator(f'.inv-offer[data-offer="{second["name"]}"]').click()
    expect(p.locator("#recipe-editor")).to_contain_text(second["name"])
    expect(p.locator('.list-mode[data-mode="none"]')).to_have_attribute("aria-pressed", "true")       # the choice stays
    p.locator('.list-mode[data-mode=""]').click()
    p.locator('.inv-made[data-made="Pitsatainas"]').click()                # a half-product: its recipe is for a batch
    expect(p.locator("#prod-item")).to_have_value(str(p.dough))
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_products_stand_in_their_groups_with_the_price(lists):
    p = lists
    p.get_by_role("button", name="Kontor", exact=True).first.click()
    p.click('#office-tabs [data-tab="catalog"]' if p.locator('#office-tabs [data-tab="catalog"]').count() else '[role="tab"]:has-text("Tooted ja hinnad")')
    t = ".cat-products"
    expect(p.locator(t)).to_be_visible()
    seen = names(p, t)
    assert seen[0].startswith("[") and len([x for x in seen if x.startswith("[")]) > 1, seen
    shot(p, "tooted")
    p.locator(f"{t} .list-together").uncheck()
    order(p, t, "Hind", -1)
    cents = p.eval_on_selector_all(f"{t} > tbody > tr", """rows => rows.filter(r => r.getClientRects().length && /\\d/.test(r.cells[1].innerText))
        .map(r => Number(r.cells[1].innerText.replace(/[^\\d]/g, '')))""")
    assert len(cents) > 2 and cents == sorted(cents, reverse=True), cents


def test_every_day_and_time_is_written_by_one_file():
    """A page that writes a date its own way shows „2026-12-28“, or the time of the wrong zone."""
    wrong = [(f.name, n) for f in STATIC.rglob("*.mjs") if f.name != "dates.mjs" for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1)
             if re.search(r"toLocale(Date|Time)String|DateTimeFormat|toLocaleString\([^)]*(dateStyle|timeZone)|new Date\([^)]*\)\.toLocaleString", line)
             and "longDay" not in line and "local-clock" not in line]
    assert not wrong, wrong
    raw = [(f.name, n) for f in STATIC.rglob("*.mjs") for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1)
           if re.search(r"el\([^)]*, \w+\.(business_date|doc_date|valid_from|due_date)\)", line)]
    assert not raw, raw


def test_a_day_reads_day_first_in_every_browser(browser, page):  # noqa: F811
    """05/06/2026 of an English browser is another day than 05.06.2026: there the day is written as ours too."""
    for locale, said in (("en-US", "05.06.2026"), ("et-EE", None)):
        p = browser.new_context(locale=locale, viewport={"width": 1280, "height": 800}).new_page()
        p.goto(f"{page.srv.base}/office/")
        p.wait_for_selector("#office-tabs, .office-tabs")
        p.click("#office-tab-invoices")
        p.fill("#invoices-to", "2026-06-05")
        p.fill("#invoices-from", "2026-06-05")
        expect(p.locator("#invoices-from")).to_have_value("2026-06-05")
        name = p.locator("#invoices-from").evaluate_handle("x => x.labels[0]")
        p.wait_for_function("([n, said]) => (n.dataset.day || null) === said", arg=[name, said], timeout=5000)
        shown = name.evaluate("n => getComputedStyle(n, '::after').content")
        assert ("05.06.2026" in shown) == bool(said), shown
        p.context.close()


def test_the_next_person_starts_with_whole_lists():
    """What one person searched for and closed is not left for the next: both are emptied where the person changes."""
    app = (STATIC / "office/app.mjs").read_text(encoding="utf-8")
    stock = (STATIC / "office/inventory.mjs").read_text(encoding="utf-8")
    assert re.search(r"function forgetPerson\(\) \{ forgetLists\(\);", app)
    assert "st.recFind = null" in stock[stock.index("function forget()"):][:600]


def test_the_start_of_a_price_is_the_time_in_estonia(browser, page):  # noqa: F811
    """F159: the box was read in the zone of the computer, so 08:00 typed in London started at 10:00."""
    p = browser.new_context(timezone_id="Europe/London", viewport={"width": 1280, "height": 800}).new_page()
    p.goto(f"{page.srv.base}/office/")
    p.click("#office-tab-catalog")
    p.locator(".cat-open", has_text="Latte").first.click()
    p.locator(".cat-new-price").first.fill("4,10")
    p.fill("#price-from", "2027-01-15T08:00")
    with p.expect_request(lambda r: r.method == "POST" and "price" in r.url) as sent:
        p.click("#price-submit")
    assert sent.value.post_data_json["valid_from"].startswith("2027-01-15T06:00")
    p.context.close()


RAW = "document.body.innerText.match(/\\b\\d{4}-\\d{2}-\\d{2}\\b.{0,20}/g) || []"


def test_no_view_shows_a_day_as_the_computer_keeps_it(lists):
    """„2026-12-28“ is for the computer: every view of the office and the stockroom writes 28.12.2026."""
    p = lists
    seen = {}
    for area in ("inventory", "office"):
        p.click(f"#area-{area}")
        tabs = p.locator(".office-tabs .category-btn")
        expect(tabs.nth(9)).to_be_attached()                       # the menu of this area is drawn
        for i in range(tabs.count()):
            name = tabs.nth(i).inner_text()
            tabs.nth(i).click()
            p.wait_for_timeout(300)                                # the live stream never lets the network be idle
            p.wait_for_function("!document.querySelector('.office-main').innerText.includes('Laadin')")
            if raw := p.evaluate(RAW):
                seen[name] = raw
    assert seen == {}
