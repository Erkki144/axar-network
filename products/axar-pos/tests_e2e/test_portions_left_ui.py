"""„Jääb 4“ on the till's product tiles: at a glance, no press; another till's sale and bill change it by itself."""

from __future__ import annotations

import os
import re

import httpx
import pytest
from playwright.sync_api import expect

from test_cashier_ui import add, no_horizontal_scroll, open_drawer, pay, sales, wait_quote

KG = 1_000_000
OFFICE = {"X-Tenant-ID": "demo", "X-Cashier-ID": "mart", "X-Role": "manager"}


def api(srv, method, path, body=None, **headers):
    r = httpx.request(method, srv.base + path, json=body, timeout=15, headers={**OFFICE, **headers})
    assert r.status_code in (200, 201), f"{path}: {r.text}"
    return r.json()


@pytest.fixture
def few(phone, server):
    """Coffee takes 20 g of beans and the shelf holds 1 kg; soup takes 200 g of potatoes and there are 1.2 kg."""
    srv = server
    regs = api(srv, "GET", "/api/v1/registers")
    loc = regs[0]["location"]["id"]
    place = next(x for x in api(srv, "GET", "/api/v1/admin/locations")["locations"] if x["id"] == loc)
    wh = next((w["id"] for w in place["warehouses"] if w["is_default"]), None) or api(srv, "POST", "/api/v1/inventory/warehouses", {
        "location_id": loc, "code": "W1", "name": "Ladu", "is_default": True})["id"]
    sup = api(srv, "POST", "/api/v1/inventory/suppliers", {"code": "TALU", "name": "Talu"})["id"]
    names = {p["name"]: p["id"] for p in api(srv, "GET", f"/api/v1/products?register_id={regs[0]['id']}")}
    lines = []
    for offer, goods, kilos, grams in (("Kohv", "Kohvioad", 1.0, 20), ("Päevasupp", "Kartul", 1.2, 200)):
        item = api(srv, "POST", "/api/v1/inventory/items", {"name": goods, "kind": "ingredient", "uom": "kg"})["id"]
        api(srv, "POST", "/api/v1/inventory/recipes", {"product_id": names[offer], "valid_from": "2026-01-01",
                                                       "lines": [{"item_id": item, "qty_micro": grams * 1000}]})
        lines.append({"item_id": item, "qty_micro": int(kilos * KG), "net_cents": 500, "vat_rate_bp": 2400})
    doc = api(srv, "POST", "/api/v1/inventory/documents", {"supplier_id": sup, "doc_type": "invoice", "doc_no": "T-1",
                                                           "doc_date": "2026-12-01", "warehouse_id": wh, "lines": lines})
    phone.sup, phone.wh, phone.potato, phone.names, phone.regs, phone.srv = sup, wh, lines[1]["item_id"], names, regs, srv
    phone.doc = doc["id"]
    return phone


def tile(page, name):
    # the whole name as a person reads it: a long one is written in syllables, each its own piece of text
    return page.locator("#product-grid .product").filter(has=page.locator(".product-name", has_text=re.compile(f"^{re.escape(name)}$")))


def shot(page, name):
    if os.environ.get("AXAR_SHOTS"):
        page.screenshot(path=f"{os.environ['AXAR_SHOTS']}/{name}.png", full_page=True)


def test_the_number_follows_the_basket_the_sale_and_the_delivery(few):
    p = few
    soup = tile(p, "Päevasupp").locator(".product-left")
    expect(soup).to_be_hidden()                                         # nothing ever came: nothing is claimed
    height = tile(p, "Päevasupp").bounding_box()["height"]
    api(p.srv, "POST", f"/api/v1/inventory/documents/{p.doc}/post")     # the goods are entered in the office
    expect(soup).to_have_text("Jääb 6")                                 # by itself
    expect(tile(p, "Kohv").locator(".product-left")).to_be_hidden()     # fifty coffees: not worth a word
    assert tile(p, "Päevasupp").bounding_box()["height"] == height
    open_drawer(p)
    add(p, "Päevasupp", 2)
    expect(soup).to_have_text("Jääb 4")
    expect(tile(p, "Päevasupp")).to_have_attribute("aria-label", "Lisa ostukorvi: Päevasupp, 5,90 €, jääb 4")
    shot(p, "jaab-telefon")
    no_horizontal_scroll(p)
    pay(p, "20,00")
    expect(p.locator("#change-due")).to_contain_text("Tagasi")          # the paid sale; the window before it says "Tagasi" too
    assert len(sales(p.srv)) == 1
    p.keyboard.press("Escape")
    seen = []
    for _ in range(12):                                                 # the basket is empty, the goods not taken yet: no jump
        seen.append(soup.inner_text())
        p.wait_for_timeout(100)
    assert set(seen) == {"Jääb 4"}, seen
    add(p, "Päevasupp", 5)                                              # more than the stock says: advice, not a refusal
    expect(soup).to_have_text("Laos 0")
    expect(p.locator("#basket-count")).to_have_text("5")
    expect(p.locator("#pay-button")).to_be_enabled()
    shot(p, "laos-0-telefon")


@pytest.mark.parametrize("by", ["cash", "card"])
def test_a_sale_on_its_way_is_not_counted_twice(few, by):
    """The server has taken the sale, its answer is still on the way: the paid basket must not be taken off once more."""
    p = few
    api(p.srv, "POST", f"/api/v1/inventory/documents/{p.doc}/post")
    soup = tile(p, "Päevasupp").locator(".product-left")
    expect(soup).to_have_text("Jääb 6")
    open_drawer(p)
    add(p, "Päevasupp", 2)
    expect(soup).to_have_text("Jääb 4")
    held = []
    p.route("**/api/v1/sales/cash" if by == "cash" else "**/api/v1/orders/*/payments", lambda r: held.append((r, r.fetch())))
    asked = []
    p.on("response", lambda r: asked.append(r.url) if "/left?" in r.url else None)
    if by == "cash":
        pay(p, "20,00")
    else:
        wait_quote(p)
        p.locator("#card-button:visible, #mini-card:visible").first.click()
        p.click("#bill-confirm")
    seen = []
    for _ in range(25):                                                 # the live stream tells of the sale meanwhile
        seen.append(soup.inner_text())
        p.wait_for_timeout(100)
    assert held and set(seen) == {"Jääb 4"}, seen
    asked.clear()
    held[0][0].fulfill(response=held[0][1])
    expect(p.locator("#basket-count")).to_have_text("0")
    for _ in range(50):
        if asked:
            break
        p.wait_for_timeout(100)
    assert asked, "after the payment the number is asked again"
    p.wait_for_timeout(300)
    assert soup.inner_text() == "Jääb 4"


def test_another_tables_bill_counts_and_a_lost_line_claims_nothing(few):
    p = few
    api(p.srv, "POST", f"/api/v1/inventory/documents/{p.doc}/post")
    soup = tile(p, "Päevasupp").locator(".product-left")
    expect(soup).to_have_text("Jääb 6")
    table = next(t for t in api(p.srv, "GET", "/api/v1/tables") if not t.get("order"))
    o = api(p.srv, "POST", f"/api/v1/tables/{table['id']}/order")
    api(p.srv, "PUT", f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "lines": [{"product_id": p.names["Päevasupp"], "quantity": 3}]})
    expect(soup).to_have_text("Jääb 3")                                 # a waiter's phone put them on a bill
    p.context.set_offline(True)
    p.route("**/left?*", lambda r: r.abort())
    add(p, "Päevasupp")
    expect(soup).to_be_hidden()                                         # not known now, so nothing is said
    p.unroute("**/left?*")
    p.context.set_offline(False)
    expect(soup).to_have_text("Jääb 2", timeout=20_000)


def test_marked_sold_out_says_only_that(few):
    p = few
    api(p.srv, "POST", f"/api/v1/inventory/documents/{p.doc}/post")
    soup = tile(p, "Päevasupp")
    expect(soup.locator(".product-left")).to_have_text("Jääb 6")
    p.click("#sold-out-mode")
    soup.click()
    expect(soup.locator(".product-price")).to_contain_text("OTSAS")
    expect(soup.locator(".product-left")).to_be_hidden()
