"""F79: what the menu shows is what the server sells, also right after a tap and also at a table.

Before: the live refresh skipped the menu while the product tapped last still had the focus, and always at a
table. The cashier read an old price to the guest, or saw a product as available that another till had marked
sold out, until something else was tapped or the view was changed.
"""

from __future__ import annotations

import httpx
import pytest
from playwright.sync_api import expect

from conftest import HEADERS
from test_cashier_ui import add, open_drawer, wait_quote
from test_live_redraw_press_ui import HOLD
from test_open_bill_price_ui import MANAGER, reprice, table
from test_sold_out_open_price_ui import tile

MODES = pytest.mark.parametrize("mode", ["express", "tables"])


def at(page, mode):
    if mode == "tables":
        table(page, "01")
        expect(page.locator("#basket-title")).to_contain_text("Laud 01")


def price(page, name):
    return tile(page, name).locator(".product-price")


def mark_sold_out(server, name):
    """Another till of the same place marks it."""
    reg = server.api("/api/v1/registers")[0]["id"]
    pid = next(p["id"] for p in server.api("/api/v1/products") if p["name"] == name)
    r = httpx.put(f"{server.base}/api/v1/registers/{reg}/sold-out", json={"product_id": pid, "sold_out": True},
                  headers=HEADERS, timeout=5)
    assert r.status_code == 200, r.text


@MODES
def test_a_new_price_reaches_the_tile_tapped_last(phone, server, mode):
    open_drawer(phone)
    at(phone, mode)
    add(phone, "Kohv")
    wait_quote(phone)
    expect(tile(phone, "Kohv")).to_be_focused()
    reprice(server, "Kohv", 410)
    reprice(server, "Päevasupp", 700)
    expect(price(phone, "Kohv")).to_have_text("4,10 €")
    expect(price(phone, "Päevasupp")).to_have_text("7,00 €")
    expect(tile(phone, "Kohv")).to_be_focused()                     # the keyboard stays where it was


@MODES
def test_a_mark_from_another_till_reaches_the_menu(phone, server, mode):
    open_drawer(phone)
    at(phone, mode)
    add(phone, "Kohv")
    wait_quote(phone)
    mark_sold_out(server, "Päevasupp")
    expect(price(phone, "Päevasupp")).to_contain_text("OTSAS")


@MODES
def test_the_menu_does_not_move_under_the_hand(phone, server, mode):
    """The chosen category, the typed search and the place on the page stay; so does the order at a table."""
    open_drawer(phone)
    at(phone, mode)
    add(phone, "Kohv")
    wait_quote(phone)
    phone.mouse.move(1, 1)                                          # a tile under the mouse is lifted by 2 px
    phone.evaluate("window.scrollTo(0, 250)")
    phone.wait_for_timeout(300)
    before = tile(phone, "Kohv").bounding_box()
    reprice(server, "Kohv", 410)
    expect(price(phone, "Kohv")).to_have_text("4,10 €")
    assert tile(phone, "Kohv").bounding_box() == before
    chosen = phone.locator("#category-bar button", has_text="Kohv")
    chosen.click()
    phone.fill("#product-search", "koh")
    reprice(server, "Kohv", 420)
    expect(price(phone, "Kohv")).to_have_text("4,20 €")
    expect(chosen).to_have_class("category-btn active")
    expect(phone.locator("#product-search")).to_have_value("koh")
    expect(phone.locator("#product-search")).to_be_focused()
    expect(phone.locator("#product-grid .product:visible")).to_have_count(1)
    expect(phone.locator("#product-module")).to_have_count(1)


def test_the_message_and_the_chosen_category_button_survive(phone, server):
    open_drawer(phone)
    mark_sold_out(server, "Kohv")
    expect(price(phone, "Kohv")).to_contain_text("OTSAS")
    tile(phone, "Kohv").click()                                     # refused, and the till says why
    note = phone.locator("#sold-out-note")
    expect(note).to_contain_text("Kohv on otsas")
    chosen = phone.locator("#category-bar button", has_text="Kohv")
    chosen.click()
    reprice(server, "Kohv", 410)
    expect(price(phone, "Kohv")).to_contain_text("4,10 €")
    expect(note).to_be_visible()
    expect(note).to_contain_text("Kohv on otsas")
    expect(chosen).to_be_focused()


def rename(server, name, new):
    pid = next(p["id"] for p in server.api("/api/v1/products") if p["name"] == name)
    path = f"{server.base}/api/v1/catalog/products/{pid}"
    version = httpx.get(path, headers=MANAGER, timeout=5).json()["version"]
    r = httpx.put(path, json={"version": version, "name": new}, headers=MANAGER, timeout=5)
    assert r.status_code == 200, r.text


@MODES
def test_a_new_name_builds_the_menu_anew_and_the_hand_stays(phone, server, mode):
    """The tiles are built again when another menu comes: what is typed, chosen and in use is carried over."""
    open_drawer(phone)
    at(phone, mode)
    add(phone, "Kohv")
    wait_quote(phone)
    old = tile(phone, "Kohv").element_handle()
    rename(server, "Päevasupp", "Supp ja leib")
    expect(tile(phone, "Supp ja leib")).to_have_count(1)
    expect(tile(phone, "Päevasupp")).to_have_count(0)
    assert not old.evaluate("x => x.isConnected")
    expect(tile(phone, "Kohv")).to_be_focused()
    phone.locator("#category-bar button", has_text="Kohv").click()
    phone.fill("#product-search", "koh")
    rename(server, "Supp ja leib", "Päevasupp")
    expect(phone.locator('#product-grid .product[aria-label*="Päevasupp"]')).to_have_count(1)
    expect(phone.locator("#category-bar button", has_text="Kohv")).to_have_class("category-btn active")
    expect(phone.locator("#product-search")).to_have_value("koh")
    expect(phone.locator("#product-search")).to_be_focused()
    expect(phone.locator("#product-grid .product:visible")).to_have_count(1)


@pytest.mark.parametrize("anew", [False, True])
def test_a_press_on_a_table_menu_is_not_lost_to_a_new_price(phone, server, anew):
    open_drawer(phone)
    at(phone, "tables")
    phone.evaluate(HOLD, r"/api/v1/products\?")
    if anew:                                                        # not only the price: every tile is built again
        rename(server, "Päevasupp", "Supp ja leib")
    reprice(server, "Kohv", 410)
    phone.wait_for_function("window.held > 0")
    kohv = tile(phone, "Kohv")
    kohv.scroll_into_view_if_needed()
    b = kohv.bounding_box()
    phone.mouse.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
    phone.mouse.down()
    phone.evaluate("window.letGo()")
    phone.wait_for_timeout(300)
    phone.mouse.up()
    expect(phone.locator("#basket-count")).to_have_text("1")
    expect(price(phone, "Kohv")).to_have_text("4,10 €")


def test_a_category_that_is_gone_does_not_leave_an_empty_menu(phone, server):
    """The office takes the last products of the chosen category off sale."""
    open_drawer(phone)
    products = server.api("/api/v1/products")
    count = {c: sum(p["category"] == c for p in products) for c in {p["category"] for p in products}}
    gone = min((c for c in count if c != "Kohv"), key=count.get)
    phone.locator("#category-bar button", has_text=gone).click()
    phone.route("**/api/v1/products?*", lambda route: route.fulfill(
        json=[p for p in route.fetch().json() if p["category"] != gone]))
    reprice(server, "Kohv", 410)
    expect(phone.locator("#category-bar button.active")).to_have_text("Kõik")
    expect(price(phone, "Kohv")).to_be_visible()


def test_the_same_menu_again_leaves_the_tiles_standing(browser, server):
    """The first word of the live stream (and each new connection) reads the menu again. The till built every tile anew,
    just after it had opened: a tile was gone from under the finger, and CI measured one that no longer stood."""
    p = browser.new_page()
    held = []
    p.route("**/api/v1/events/stream*", lambda r: held.append(r) if not held else r.continue_())
    p.goto(f"{server.base}/one/")
    p.wait_for_selector("#product-grid .product")
    while not held:
        p.wait_for_timeout(20)
    p.wait_for_timeout(500)                                         # what the opening itself asked for has been answered
    p.evaluate("window.stood = [...document.querySelectorAll('#product-grid > *')]")
    with p.expect_response(lambda r: "/api/v1/products" in r.url):
        held[0].continue_()
    p.wait_for_timeout(300)
    assert p.evaluate("[window.stood.length > 12, window.stood.every((x) => x.isConnected)]") == [True, True]
    reprice(server, "Kohv", 410)                                    # a new price is written on the tile that stands
    expect(price(p, "Kohv")).to_have_text("4,10 €")
    assert p.evaluate("window.stood.every((x) => x.isConnected)")
    p.close()
