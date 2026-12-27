"""Paid extras in the browser (ROADMAP_ONE 1.5): the office adds "Kaerapiim +0,50", a second person approves the price,
the cashier puts it on one of two coffees, the cook and the receipt show it on that coffee."""

import uuid

import httpx
import pytest
from playwright.sync_api import expect

from test_cashier_ui import add, no_horizontal_scroll, open_drawer, pay, wait_quote
from test_catalog_ui import SECOND, pending, second, shop  # noqa: F401 - fixture


def approve_all(srv):
    for v in pending(srv):
        second(srv, "POST", f"/api/v1/pricing/prices/{v['id']}/approve", {})


def product_id(srv, name):
    return next(x["id"] for x in srv.api("/api/v1/products") if x["name"] == name)


def give(srv, product, name, cents):
    """The same through the API, for the tests of the till alone."""
    second(srv, "POST", f"/api/v1/catalog/products/{product_id(srv, product)}/extras", {"name": name, "base_price_cents": cents})
    # proposed by the second person here, so a third one approves
    for v in pending(srv):
        httpx.post(f"{srv.base}/api/v1/pricing/prices/{v['id']}/approve", json={}, timeout=5,
                   headers={**SECOND, "X-Cashier-ID": "jaan", "Idempotency-Key": str(uuid.uuid4())}).raise_for_status()


def open_card(p, srv, name):
    p.goto(f"{srv.base}/office/")
    p.click("#office-tab-catalog")
    p.fill("#cat-search", name)
    p.locator(".cat-open", has_text=name).first.click()


def test_from_the_office_to_the_receipt(shop):  # noqa: F811
    p, srv = shop, shop.srv
    open_card(p, srv, "Latte")
    p.fill("#extra-name", "Kaerapiim")
    p.click("#extra-add")
    expect(p.locator("#extra-msg")).to_contain_text("Uuel lisandil peab olema hind.")
    p.fill("#extra-price", "0,50")
    p.click("#extra-add")
    expect(p.locator("#cat-extras li[data-extra='Kaerapiim']")).to_contain_text("hind ootab kinnitust")
    approve_all(srv)

    # the same milk with another coffee: no second price, no second stock
    open_card(p, srv, "Cappuccino")
    p.fill("#extra-name", "kaerapiim")
    p.click("#extra-add")
    expect(p.locator("#cat-extras li[data-extra='Kaerapiim']")).to_contain_text("+0,50 €")

    p.goto(f"{srv.base}/one/")
    p.wait_for_selector("#product-grid .product")
    expect(p.locator("#product-grid .product", has_text="Kaerapiim")).to_have_count(0)
    open_drawer(p)
    add(p, "Latte", 2)
    p.locator(".cart-row .note-btn", has_text="Lisandid").click()
    milk = p.locator(".extra-option", has_text="Kaerapiim")
    milk.click()
    expect(milk).to_have_attribute("aria-pressed", "true")
    p.click("#note-one")                                             # one of the two
    rows = p.locator(".cart-row")
    expect(rows).to_have_count(2)
    wait_quote(p)
    with_milk = rows.filter(has=p.locator(".cart-extras"))
    expect(with_milk.locator(".cart-extras")).to_have_text("+ Kaerapiim 0,50 €")
    expect(with_milk.locator(".cart-price")).to_have_text("4,30 €")
    expect(p.locator("#total")).to_have_text("8,10 €")
    p.reload()                                                       # the basket comes back with it
    wait_quote(p)
    expect(p.locator("#total")).to_have_text("8,10 €")
    add(p, "Latte")                                                  # a tap adds a plain one
    expect(with_milk.locator(".qty-count")).to_have_text("1")
    pay(p, "20")
    expect(p.locator("#receipt")).to_contain_text("+ Kaerapiim")
    p.click("#next-customer")
    p.click('[data-mode="kitchen"]')
    expect(p.locator(".ticket .ticket-note")).to_have_text("↳ + Kaerapiim")


def test_a_table_bill_takes_and_loses_an_extra_and_a_card_pays_it(shop):  # noqa: F811
    p, srv = shop, shop.srv
    give(srv, "Latte", "Kaerapiim", 50)
    p.goto(f"{srv.base}/one/")
    p.wait_for_selector("#product-grid .product")
    open_drawer(p)
    p.click('[data-mode="tables"]')
    p.locator("#table-grid .table-card", has_text="Laud 02").click()
    add(p, "Latte")
    wait_quote(p)
    for total in ("4,30 €", "3,80 €", "4,30 €"):                     # on, off, on
        p.locator(".cart-row .note-btn").click()
        p.locator(".extra-option").click()
        p.click("#note-save")
        expect(p.locator("#total")).to_have_text(total)
    p.click("#send-button")
    expect(p.locator(".cart-row .note-btn")).to_be_disabled()        # the cook has it
    p.click("#card-button")
    p.click("#bill-confirm")
    expect(p.locator("#receipt")).to_contain_text("+ Kaerapiim")


@pytest.mark.parametrize("w,h", [(390, 844), (768, 1024), (1280, 800)])
def test_many_extras_fit_every_screen(shop, w, h):  # noqa: F811
    p, srv = shop, shop.srv
    for i, name in enumerate(["Kaerapiim", "Karamellisiirup ja vahukoor", "Topeltespresso", "Laktoosivaba piim"]):
        give(srv, "Latte", name, 50 + i)
    p.set_viewport_size({"width": w, "height": h})
    p.goto(f"{srv.base}/one/")
    p.wait_for_selector("#product-grid .product")
    add(p, "Latte")
    p.locator(".cart-row .note-btn").click()
    for b in p.locator(".extra-option").all():
        b.click()
        box = b.bounding_box()
        assert box["height"] >= 48 and box["x"] >= 0 and box["x"] + box["width"] <= w, box
        assert b.evaluate("(x) => x.scrollWidth <= x.clientWidth")
    p.click("#note-save")
    expect(p.locator(".cart-extras")).to_contain_text("+ Laktoosivaba piim 0,53 €")
    no_horizontal_scroll(p)
