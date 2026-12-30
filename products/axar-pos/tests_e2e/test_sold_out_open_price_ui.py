"""Sold out ("otsas") and free amount ("vaba summa") on the real till.

1. "Märgi otsas" mode: a tap marks Kohv sold out; the tile is greyed with
   OTSAS, a normal tap refuses it, and the server refuses a sale. A second
   tap in the mode makes it available again.
2. Free amount: the keypad types 12,40 for "Vaba summa (KM 24%)"; the basket
   and the receipt carry 12,40 with the server's VAT; a second amount adds up.
"""

from __future__ import annotations

import os

import pytest
from playwright.sync_api import expect

from test_cashier_ui import add, open_drawer, pay, sales

SHOTS = os.environ.get("AXAR_SHOT_DIR")


def shot(page, name):
    if SHOTS:
        page.screenshot(path=os.path.join(SHOTS, f"{name}.png"), full_page=True)


def tile(page, name):
    return page.locator("#product-grid .product", has_text=name).first


def test_mark_sold_out_and_back(phone, server):
    open_drawer(phone)
    phone.click("#sold-out-mode")
    expect(phone.locator("#sold-out-note")).to_be_visible()
    tile(phone, "Kohv").click()
    expect(tile(phone, "Kohv")).to_have_class("product sold-out")
    expect(tile(phone, "Kohv")).to_contain_text("OTSAS")
    shot(phone, "till-sold-out-mode")
    phone.click("#sold-out-mode")                                   # Valmis
    tile(phone, "Kohv").click()                                     # a normal tap does not add it
    expect(phone.locator("#basket-count")).to_have_text("0")
    expect(phone.locator("#sold-out-note")).to_contain_text("otsas")
    kohv = next(p for p in server.api("/api/v1/products?register_id=" + str(server.api("/api/v1/registers")[0]["id"]))
                if p["sku"] == "KOHV")
    assert kohv["sold_out"] is True
    phone.click("#sold-out-mode")
    tile(phone, "Kohv").click()                                     # back on sale
    expect(tile(phone, "Kohv")).to_have_class("product")
    phone.click("#sold-out-mode")
    add(phone, "Kohv")
    expect(phone.locator("#basket-count")).to_have_text("1")


@pytest.mark.parametrize("lands", ["while the mark is being saved", "after the mark was saved"])
def test_a_mark_survives_a_product_list_that_was_already_on_its_way(phone, lands):
    """A list read before the mark arrives after the tap. Before: the tile said OTSAS, but a tap added the product
    (or the mark vanished from the tile)."""
    open_drawer(phone)
    lists, marks = [], []

    def hold(store):                                                # the server has answered; the answer is on its way
        return lambda route: route.continue_() if store else store.append((route, route.fetch()))

    def land(store, path):
        route, answer = store[0]
        with phone.expect_response(path):
            route.fulfill(response=answer)
        phone.wait_for_timeout(100)

    def wait_for(store):
        for _ in range(100):
            if store:
                return
            phone.wait_for_timeout(50)
        raise AssertionError("the till did not ask")
    phone.route("**/api/v1/products?*", hold(lists))
    phone.route("**/sold-out", hold(marks))
    phone.click('[data-mode="manager"]')
    phone.click('[data-mode="express"]')                            # reads the marks of the other tills
    wait_for(lists)
    phone.click("#sold-out-mode")
    tile(phone, "Kohv").click()
    wait_for(marks)
    if lands.startswith("while"):
        land(lists, "**/api/v1/products?*")
        land(marks, "**/sold-out")
    else:
        land(marks, "**/sold-out")
        land(lists, "**/api/v1/products?*")
    expect(tile(phone, "Kohv")).to_have_class("product sold-out")
    phone.click("#sold-out-mode")                                   # Valmis
    tile(phone, "Kohv").click()
    expect(phone.locator("#sold-out-note")).to_contain_text("Kohv on otsas")
    expect(phone.locator("#basket-count")).to_have_text("0")
    expect(tile(phone, "Kohv")).to_have_class("product sold-out")


def test_free_amount_keypad_sale(phone, server):
    open_drawer(phone)
    tile(phone, "Vaba summa").click()
    for k in ["1", "2", ",", "4", "0"]:
        phone.locator("#modal-content .keypad .key", has_text=k).first.click()
    expect(phone.locator("#free-amount")).to_have_value("12,40")
    shot(phone, "till-free-amount")
    phone.click("#free-amount-add")
    line = phone.locator("#basket-items .cart-row", has_text="Vaba summa")
    expect(line.locator(".cart-detail")).to_have_text("vaba summa")
    expect(line.locator(".cart-price")).to_have_text("12,40 €")
    # a second amount adds up on the same line
    tile(phone, "Vaba summa").click()
    phone.fill("#free-amount", "1,60")
    phone.click("#free-amount-add")
    line = phone.locator("#basket-items .cart-row", has_text="Vaba summa")
    expect(line.locator(".cart-detail")).to_have_text("vaba summa")
    expect(line.locator(".cart-price")).to_have_text("14,00 €")
    # over the POS limit (200,00 €) is refused before it is sent
    tile(phone, "Vaba summa").click()
    phone.fill("#free-amount", "500")
    phone.click("#free-amount-add")
    expect(phone.locator("#modal-content .dialog-error")).to_contain_text("ületab")
    phone.click("#close-modal")
    pay(phone, "20,00")
    expect(phone.locator("#receipt")).to_contain_text("14,00")
    sale = sales(server)[0]
    assert sale["total_cents"] == 1400
