"""The product card in blocks and the register as a sheet (owner 30.12), in the browser.

Who and how, written down before the code:
- Everything of one product on one page; the register makes room and comes back as it was.
- Figures without a press; a discount, a minimum and a counted shelf are done where they are seen (one field, one press).
- What is typed in one block stays when another block is saved. Leaving with something unsaved asks.
- Many products: the list itself is changed, a choice is saved at once; a refused one goes back and says why.
- Computer, laptop, tablet and phone; a broken connection; a double press."""

from __future__ import annotations

import os

import pytest
from playwright.sync_api import expect

from test_catalog_ui import second, shop  # noqa: F401  (fixture)


def product(srv, name):
    return next(x for x in second(srv, "GET", "/api/v1/catalog/products?include_inactive=true") if x["name"] == name)


def with_stock(srv, name="Kohv", milk=False):
    p = product(srv, name)
    it = second(srv, "POST", "/api/v1/inventory/items", {"sku": "UBA", "name": "Kohviuba", "kind": "ingredient", "uom": "kg"})
    lines = [{"item_id": it["id"], "qty_micro": 18_000}]
    if milk:                                                             # several ingredients are folded, each with its sum
        more = second(srv, "POST", "/api/v1/inventory/items", {"sku": "PIIM", "name": "Piim", "kind": "ingredient", "uom": "l"})
        lines.append({"item_id": more["id"], "qty_micro": 100_000})
    second(srv, "POST", "/api/v1/inventory/recipes", {"product_id": p["id"], "valid_from": "2026-01-01", "lines": lines})
    return p, it


def open_card(p, name):
    p.goto(f"{p.srv.base}/office/"); p.click("#office-tab-catalog")
    p.locator(".cat-open", has_text=name).first.click()
    expect(p.locator("#card-facts")).to_be_visible()


def fact(p, key):
    return p.locator(f"[data-fact='{key}']")


def test_a_shelf_is_counted_and_a_minimum_set_where_they_are_seen(shop):  # noqa: F811
    p, srv = shop, shop.srv
    with_stock(srv); open_card(p, "Kohv")
    expect(fact(p, "cost")).to_contain_text("ostuhind puudub: Kohviuba")
    p.fill("#card-short", "Must")                                        # typed in another block, not saved
    box = p.locator("[data-goods='Kohviuba']").first
    row = box.locator("tr[data-warehouse]").first
    seen = row.locator("input[aria-label*='loetud kogus']"); low = row.locator("input[aria-label*='miinimum']")
    expect(row.locator(".card-count")).to_be_hidden()                    # nothing typed, nothing to press
    seen.fill("kaks"); row.locator(".card-count").click()
    expect(p.locator("#card-stock-msg")).to_contain_text("Vigane kogus: kaks"); expect(seen).to_be_focused()
    seen.fill("2,5"); row.locator(".card-count").dblclick()
    expect(p.locator("#card-stock-msg")).to_contain_text("laos 2,5 kg (juurde 2,5 kg)")
    expect(fact(p, "stock")).to_contain_text("2,5 kg")
    counts = [c for c in second(srv, "GET", "/api/v1/inventory/counts") if c["status"] == "posted"]
    assert len(counts) == 1
    low.fill("3"); low.press("Enter")
    expect(p.locator("#card-stock-msg")).to_contain_text("miinimum 3 kg"); expect(row).to_contain_text("alla miinimumi")
    p.evaluate("window.confirm = (t) => { window.asked = t; return false; }")      # „nothing left at all?“ – no
    seen.fill("0"); seen.press("Enter")
    assert "pole kaupa „Kohviuba“ enam üldse" in p.evaluate("window.asked")
    expect(fact(p, "stock")).to_contain_text("2,5 kg")
    p.evaluate("window.confirm = () => true"); seen.press("Enter")
    expect(p.locator("#card-stock-msg")).to_contain_text("laos 0 kg (puudu 2,5 kg)")
    expect(p.locator("#card-short")).to_have_value("Must")
    p.click("#card-save"); expect(p.locator("#announcer")).to_have_text("Tootekaart salvestati")


def test_discounts_of_one_product(shop):  # noqa: F811
    p, srv = shop, shop.srv
    kohv, tee = product(srv, "Kohv"), product(srv, "Tee")
    second(srv, "POST", "/api/v1/catalog/discounts", {"name": "Tudeng", "pct": 10})
    second(srv, "POST", "/api/v1/catalog/discounts", {"name": "Tee tund", "pct": 20, "everything": False, "product_ids": [tee["id"]]})
    open_card(p, "Kohv"); box = p.locator("#card-discounts")
    expect(box).to_contain_text("Kõigile toodetele kehtivad: Tudeng (10 %)")
    p.click("#card-discount-add"); expect(p.locator("#card-discounts-msg")).to_contain_text("Vali soodustus")
    p.select_option("#card-discount-pick", label="Tee tund · 20 %"); p.click("#card-discount-add")
    expect(p.locator("[data-discount='Tee tund']")).to_be_visible()
    d = next(x for x in second(srv, "GET", "/api/v1/catalog/discounts") if x["name"] == "Tee tund")
    assert sorted(d["product_ids"]) == sorted([kohv["id"], tee["id"]])
    p.get_by_role("button", name="Eemalda soodustus: Tee tund").click()
    expect(p.locator("[data-discount='Tee tund']")).to_have_count(0)
    p.select_option("#card-discount", "0"); p.click("#card-save")
    expect(box).to_contain_text("Sellele tootele soodustust ei anta")


def test_the_register_makes_room_and_comes_back(shop):  # noqa: F811
    p = shop
    p.goto(f"{p.srv.base}/office/"); p.click("#office-tab-catalog")
    names = p.locator(".cat-open"); first, following = names.nth(0).inner_text(), names.nth(1).inner_text()
    names.nth(0).click(); expect(p.locator("#card-facts")).to_be_visible()
    for hidden in ("#cat-tree", "#cat-product-list", "#cat-new", "#cat-file"):
        expect(p.locator(hidden)).to_be_hidden()
    p.click("#card-next"); expect(p.locator(".card-title")).to_contain_text(following)
    p.click("#card-prev"); expect(p.locator(".card-title")).to_contain_text(first)
    p.fill("#card-short", "Pooleli")
    p.evaluate("window.confirm = () => false"); p.click("#card-back")
    expect(p.locator("#card-short")).to_have_value("Pooleli")           # stayed
    p.evaluate("window.confirm = () => true"); p.click("#card-back")
    expect(p.locator("#cat-product-list")).to_be_visible(); expect(names.nth(0)).to_be_focused()


def test_without_the_figures_the_card_still_works(shop):  # noqa: F811
    p = shop
    p.route("**/overview", lambda r: r.abort())
    p.goto(f"{p.srv.base}/office/"); p.click("#office-tab-catalog"); p.locator(".cat-open", has_text="Kohv").first.click()
    expect(p.locator("#cat-card")).to_contain_text("kokkuvõtet ei saanud laadida")
    p.fill("#card-short", "Must"); p.click("#card-save")
    expect(p.locator("#announcer")).to_have_text("Tootekaart salvestati")


def test_the_list_as_a_sheet(shop):  # noqa: F811
    p, srv = shop, shop.srv
    p.goto(f"{srv.base}/office/"); p.click("#office-tab-catalog"); p.click("#cat-quick")
    cell = lambda name, key: p.locator(f"[data-product='{product(srv, name)['id']}'] [data-quick='{key}']")  # noqa: E731
    cell("Kohv", "discount").select_option("0"); cell("Kohv", "station").select_option("kitchen")      # two at once on one row
    row = p.locator(f"[data-product='{product(srv, 'Kohv')['id']}']")
    expect(row.locator(".quick-at", has_text="salvestatud")).to_have_count(2)
    now = product(srv, "Kohv"); assert (now["discount_max_pct"], now["prep_station"]) == (0, "kitchen")
    second(srv, "PUT", f"/api/v1/catalog/products/{product(srv, 'Tee')['id']}", {"version": product(srv, "Tee")["version"], "short_name": "T"})
    was = cell("Tee", "shown").input_value(); cell("Tee", "shown").select_option("hidden")            # somebody was there before
    expect(p.locator(f"[data-product='{product(srv, 'Tee')['id']}'] .quick-at.bad")).to_contain_text("Keegi muutis seda toodet vahepeal")
    expect(cell("Tee", "shown")).to_have_value(was); assert not product(srv, "Tee")["hidden_at_till"]
    for wide in (390, 768, 1366):                                        # no choice hangs over the edge
        p.set_viewport_size({"width": wide, "height": 844})
        assert p.evaluate("[...document.querySelectorAll('[data-quick]')].every((x) => x.getBoundingClientRect().right <= innerWidth)"), wide
        if os.environ.get("SHOTS"):
            cell("Kohv", "tax").scroll_into_view_if_needed(); p.screenshot(path=f"{os.environ['SHOTS']}/z-{wide}.png")
    p.click("#cat-quick"); expect(p.locator("[data-quick]")).to_have_count(0)


@pytest.mark.parametrize("size", [(1920, 1000), (1366, 650), (768, 1024), (390, 844)])
def test_every_size(shop, size):  # noqa: F811
    p = shop
    p.set_viewport_size({"width": size[0], "height": size[1]}); with_stock(p.srv, milk=True); open_card(p, "Kohv")
    p.locator(".card-goods > summary").first.click()
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    p.locator(".card-nav button", has_text="Lisandid").click()
    expect(p.locator("#card-part-extras .section-label")).to_be_in_viewport()
    if size[0] > 700:
        expect(p.locator("#card-save")).to_be_in_viewport()              # one press away wherever the person is
    if os.environ.get("SHOTS"):
        p.screenshot(path=f"{os.environ['SHOTS']}/pc-{size[0]}.png", full_page=size[0] == 390)


def test_the_menu_leads_from_a_card_to_the_list_unless_something_is_typed(shop):  # noqa: F811
    p = shop
    p.goto(f"{p.srv.base}/office/"); p.click("#office-tab-catalog"); p.locator(".cat-open", has_text="Kohv").first.click()
    expect(p.locator("#card-name")).to_be_visible()
    p.fill("#card-short", "Must")                                        # not saved: the press in the menu loses nothing
    p.click("#office-tab-catalog")
    expect(p.locator("#card-short")).to_have_value("Must")
    p.click("#card-save")
    expect(p.locator("#announcer")).to_have_text("Tootekaart salvestati")
    expect(p.locator("#card-facts")).to_be_visible()
    p.click("#office-tab-today")
    expect(p.locator("#today-figures")).to_be_visible()
    p.click("#office-tab-catalog")
    expect(p.locator("#card-name")).to_have_count(0)
    expect(p.locator("#new-sku")).to_be_visible()                        # the form of a new product is back as well
    expect(p.locator("#cat-product-list")).to_contain_text("Kohv")


def test_the_chosen_part_stays_in_sight_when_a_block_above_it_comes_later(shop):  # noqa: F811
    """The places of the product load after the card. A part chosen before that was pushed off the screen (F203)."""
    p, held = shop, []
    p.set_viewport_size({"width": 1920, "height": 1000})
    seen = p.srv.api(f"/api/v1/catalog/products/{product(p.srv, 'Kohv')['id']}/menu-placements")
    seen["locations"] = [{**row, "location_code": f"{row['location_code']}{n}"} for n in range(12) for row in seen["locations"]]
    p.route("**/menu-placements", lambda r: held.append(r))
    open_card(p, "Kohv")
    p.locator(".card-nav button", has_text="Lisandid").click()
    label = p.locator("#card-part-extras .section-label")
    expect(label).to_be_in_viewport()
    held.pop().fulfill(json=seen)
    expect(p.locator("#cat-menu-usage-result tr[data-location]")).to_have_count(len(seen["locations"]))
    p.wait_for_timeout(200)
    expect(label).to_be_in_viewport()
    # Whoever has moved on by themselves is not pulled back.
    p.mouse.move(900, 600); p.mouse.wheel(0, -5000)
    expect(p.locator("#card-facts")).to_be_in_viewport()
    p.evaluate("document.querySelector('#card-part-places').append(Object.assign(document.createElement('div'), { style: 'height:400px' }))")
    p.wait_for_timeout(200)
    expect(p.locator("#card-facts")).to_be_in_viewport()
