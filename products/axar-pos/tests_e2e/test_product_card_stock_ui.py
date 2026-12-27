"""Owner 25.12: products, stock goods and recipes in one place. On the product card one chooses what a sale
takes from stock, and makes the stock goods and their group there too (in the browser, with a real sale)."""

from __future__ import annotations

import httpx
from playwright.sync_api import expect

from test_cashier_ui import add, open_drawer, pay
from test_catalog_ui import SECOND, pending, second
from test_inventory_ui import open_inventory, open_till, page  # noqa: F401  (fixture)


def open_card(p, name):
    p.goto(f"{p.srv.base}/office/")
    p.click("#office-tab-catalog")
    p.locator(".cat-open", has_text=name).click()
    expect(p.locator("#cat-stock .stock-ways")).to_be_visible()


def way(p, key):
    p.locator(f"#cat-stock [data-way='{key}']").first.click()


def goods(srv):
    return {x["name"]: x for x in httpx.get(f"{srv.base}/api/v1/inventory/items", headers=SECOND, timeout=5).json()}


def groups(srv):
    return {x["name"]: x["id"] for x in httpx.get(f"{srv.base}/api/v1/inventory/item-groups", headers=SECOND, timeout=5).json()}


def test_a_new_drink_is_entered_once_and_sold_from_stock(page):  # noqa: F811
    p, srv = page, page.srv
    p.goto(f"{srv.base}/office/")
    p.click("#office-tab-catalog")
    p.fill("#new-sku", "MORSS")
    p.fill("#new-name", "Jõhvikamorss")
    p.fill("#new-price", "3,20")
    p.click("#new-submit")
    way(p, "item")                                                       # the new product's card is open already
    expect(p.locator("#link-new-name")).to_have_value("Jõhvikamorss")
    p.fill("#card-short", "Morss")                                       # typed above, not saved yet
    if not p.locator("#link-new-save").is_visible():
        p.click("#link-new-item summary")
    p.select_option("#link-new-group", "new")
    p.click("#link-new-save")
    expect(p.locator("#link-new-msg")).to_contain_text("Sisesta uue rühma nimi")
    p.fill("#link-new-group-name", "Pudelijoogid")
    p.dblclick("#link-new-save")                                         # an impatient double click makes one
    expect(p.locator("#cat-stock")).to_contain_text("Iga müük võtab laost 1 tk: Jõhvikamorss")
    made = goods(srv)["Jõhvikamorss"]
    assert (made["sku"], made["kind"], made["uom"], made["group_id"]) == ("MORSS", "resale", "pcs", groups(srv)["Pudelijoogid"])
    expect(p.locator("#card-short")).to_have_value("Morss")              # the rest of the card was kept ...
    p.click("#card-save")
    expect(p.locator("#announcer")).to_have_text("Tootekaart salvestati")     # ... and can be saved
    expect(p.locator("#card-short")).to_have_value("Morss")

    second(srv, "POST", f"/api/v1/pricing/prices/{pending(srv)[0]['id']}/approve", {})
    open_till(p)
    open_drawer(p)
    add(p, "Jõhvikamorss", 2)
    pay(p, "20,00")
    expect(p.locator("#change-due")).to_be_visible()                     # paid; leaving earlier drops the payment
    open_inventory(p)
    p.locator('[data-tab="stock"]').click()
    expect(p.locator("tr[data-item='MORSS']")).to_contain_text("−2 tk", timeout=10_000)   # booked by the worker


def test_a_recipe_with_a_new_ingredient_is_written_on_the_card(page):  # noqa: F811
    p, srv = page, page.srv
    open_card(p, "Cappuccino")
    expect(p.locator("#cat-stock [aria-pressed='true']")).to_contain_text("Ei arvesta ladu")
    way(p, "recipe")
    for name, uom, qty in (("Kohvioad", "kg", "18"), ("Piim", "l", "150")):
        p.click("#recipe-new-item summary")
        p.fill("#ing-name", name)
        p.select_option("#ing-uom", uom)
        p.click("#ing-add")
        line = p.locator(".recipe-line").last
        expect(line.locator(".inv-item")).to_have_value(str(goods(srv)[name]["id"]))
        expect(line.locator(".inv-qty")).to_be_focused()
        expect(line.locator(".recipe-unit")).to_be_visible()             # g / ml, never a silent kg or litre
        expect(line.locator(".recipe-unit")).to_have_value("small")
        line.locator(".inv-qty").fill(qty)
    expect(p.locator(".recipe-line")).to_have_count(2)                   # the first empty line was used
    p.click("#recipe-new-item summary")                                  # the same goods are not made twice
    p.fill("#ing-name", " piim ")
    p.click("#ing-add")
    expect(p.locator("#ing-msg")).to_contain_text("on juba olemas")
    way(p, "item")                                                       # a look elsewhere keeps what is typed
    way(p, "recipe")
    expect(p.locator(".recipe-line .inv-qty").first).to_have_value("18")
    p.dblclick("#recipe-save")
    expect(p.locator("#cat-stock")).to_contain_text("Retsept salvestatud")
    expect(p.locator("#cat-stock [aria-pressed='true']")).to_contain_text("Retsept")
    expect(p.locator("#cat-stock")).to_contain_text("Kehtiv versioon 1")
    have = goods(srv)
    assert sorted(have) == ["Kohvioad", "Piim"]
    pid = next(x["id"] for x in second(srv, "GET", "/api/v1/catalog/products") if x["name"] == "Cappuccino")
    saved = httpx.get(f"{srv.base}/api/v1/inventory/recipes?product_id={pid}", headers=SECOND, timeout=5).json()
    assert {x["item_id"]: x["qty_micro"] for x in saved["lines"]} == {
        have["Kohvioad"]["id"]: 18_000, have["Piim"]["id"]: 150_000}     # 18 g and 150 ml

    open_inventory(p)                                                    # the stock area shows the same recipe
    p.locator('[data-tab="recipes"]').click()
    offer = p.locator(".inv-offer[data-offer='Cappuccino']")
    expect(offer).to_contain_text("retsept")
    offer.click()
    expect(p.locator("#recipe-lines .recipe-line")).to_have_count(2)
    expect(p.locator("#recipe-lines .inv-qty").nth(1)).to_have_value("150")

    open_card(p, "Cappuccino")                                           # off, and on again with the kept recipe
    way(p, "none")
    p.click("#stock-off")
    expect(p.locator("#cat-stock")).to_contain_text("Müük laoseisu enam ei muuda")
    expect(p.locator("#cat-stock [aria-pressed='true']")).to_contain_text("Ei arvesta ladu")
    way(p, "recipe")
    expect(p.locator("#cat-stock")).to_contain_text("Praegu müük seda ei kasuta")
    p.click("#recipe-save")
    expect(p.locator("#cat-stock")).to_contain_text("Kehtiv versioon 2")


def test_somebody_elses_change_is_not_overwritten_and_a_phone_shows_it_all(page):  # noqa: F811
    p, srv = page, page.srv
    p.set_viewport_size({"width": 360, "height": 740})
    open_card(p, "Kohv")
    product = next(x for x in second(srv, "GET", "/api/v1/catalog/products") if x["name"] == "Kohv")
    second(srv, "PUT", f"/api/v1/catalog/products/{product['id']}", {"version": product["version"], "short_name": "Must"})
    way(p, "item")
    if not p.locator("#link-new-save").is_visible():
        p.click("#link-new-item summary")
    p.click("#link-new-save")
    expect(p.locator("#cat-stock")).to_contain_text("Iga müük võtab laost 1 tk: Kohv")
    p.click("#card-save")                                                # this card is older than Mari's change
    expect(p.locator("#card-msg [role=alert]")).to_be_visible()
    now = second(srv, "GET", f"/api/v1/catalog/products/{product['id']}")
    assert (now["short_name"], now["stock_mode"]) == ("Must", "item")
    way(p, "recipe")
    expect(p.locator("#cat-stock")).to_contain_text("eemalda enne seos laokaubaga")
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
