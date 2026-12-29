"""Office „Toorainekulu“: a delivery gets dearer, the first page says so, and one press proposes the price that keeps the limit."""

from __future__ import annotations

import os
import re

import httpx
import pytest
from playwright.sync_api import expect

from test_inventory_ui import page  # noqa: F401  (fixture)
from test_office_sales_ui import MGR

KG = 1_000_000


def api(srv, method, path, body=None, who="mart"):
    r = httpx.request(method, srv.base + path, json=body, timeout=15, headers={**MGR, "X-Cashier-ID": who})
    assert r.status_code in (200, 201), f"{path}: {r.text}"
    return r.json()


@pytest.fixture
def m(page):  # noqa: F811
    """Two pizzas with 100 g and 150 g of cheese at 8.00 a kilo, a drink without a recipe."""
    srv = page.srv
    place = api(srv, "GET", "/api/v1/admin/locations")["locations"][0]
    wh = next((w["id"] for w in place["warehouses"]), None) or api(srv, "POST", "/api/v1/inventory/warehouses", {
        "location_id": place["id"], "code": "W1", "name": "Ladu", "is_default": True})["id"]
    sup = api(srv, "POST", "/api/v1/inventory/suppliers", {"code": "JUUST", "name": "Juustukoda"})["id"]
    cheese = api(srv, "POST", "/api/v1/inventory/items", {"name": "Juust", "kind": "ingredient", "uom": "kg"})["id"]
    page.n = 0

    def buy(kilos, net):
        page.n += 1
        d = api(srv, "POST", "/api/v1/inventory/documents", {
            "supplier_id": sup, "doc_type": "invoice", "doc_no": f"J-{page.n}", "doc_date": f"2026-12-0{page.n}", "warehouse_id": wh,
            "lines": [{"item_id": cheese, "qty_micro": kilos * KG, "net_cents": net, "vat_rate_bp": 2400}]})
        api(srv, "POST", f"/api/v1/inventory/documents/{d['id']}/post")

    group = api(srv, "POST", "/api/v1/catalog/groups", {"name": "Pitsad"})["id"]
    page.offers = {}
    for name, cents, grams in (("Juustupitsa", 500, 100), ("Suur pitsa", 800, 150)):
        p = api(srv, "POST", "/api/v1/catalog/products", {"name": name, "base_price_cents": cents, "group_id": group})["product"]["id"]
        api(srv, "POST", "/api/v1/inventory/recipes", {"product_id": p, "valid_from": "2026-01-01",
                                                       "lines": [{"item_id": cheese, "qty_micro": grams * 1000}]})
        page.offers[name] = p
    approve(srv)
    buy(10, 80_00)
    page.buy = buy
    return page


def approve(srv):
    ids = [x["id"] for x in api(srv, "GET", "/api/v1/pricing/prices/pending", who="teine")]
    api(srv, "POST", "/api/v1/pricing/prices/approve", {"version_ids": ids}, who="teine")


def open_margins(p):
    p.goto(f"{p.srv.base}/office/")
    p.click("#office-tab-margins")
    expect(p.locator("#margins")).to_be_visible()


def shot(p, name):
    if os.environ.get("AXAR_SHOTS"):
        for w, h in ((1280, 900), (390, 844)):
            p.set_viewport_size({"width": w, "height": h})
            assert p.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"{name} {w} moves sideways"
            p.screenshot(path=f"{os.environ['AXAR_SHOTS']}/{name}-{w}.png", full_page=True)
        p.set_viewport_size({"width": 1280, "height": 900})


def card(p, name):
    return p.locator(f"#margins-over [data-product='{p.offers[name]}']")


def test_a_dearer_delivery_leads_from_the_first_page_to_a_proposed_price(m):
    p = m
    open_margins(p)
    expect(p.locator("#cost-limit-hint")).to_have_text("Tühi: piiri ei ole.")
    p.fill("#cost-limit", "20")
    expect(p.locator("#cost-limit-hint")).to_have_text("Muuks jääb hinnast vähemalt 80 %.")
    p.press("#cost-limit", "Enter")
    expect(p.locator("#margins-ok")).to_be_visible()                    # 0.80 of 4.03 is 19.9 %; 1.20 of 6.45 is 18.6 %
    shot(p, "toorainekulu-korras")
    p.click("#office-tab-today")
    expect(p.locator("#today-figures")).to_be_visible()
    expect(p.locator("[data-waits=over_cost]")).to_have_count(0)

    p.buy(1, 10_00)                                                     # 8.00 -> 10.00
    p.click("#today-refresh")
    row = p.locator("[data-waits=over_cost]")
    expect(row).to_contain_text("2 toote tooraine on üle piiri")
    expect(row).to_contain_text("Juustupitsa")
    row.click()
    c = card(p, "Juustupitsa")
    expect(c.locator(".margin-next")).to_contain_text("1,00 € ehk 24,8 %")
    expect(c.locator(".margin-why")).to_have_text(re.compile(r"Juust kallines: 8,00 € → 10,00 € / kg \(\+25 %\)\. Dokument J-2, "))
    expect(c.locator(".margin-price")).to_have_value("6,20")            # 1.00 / 20 % = 5.00; with VAT 6.20
    card(p, "Suur pitsa").locator(".margin-price").fill("9,90")          # typed, not sent yet
    shot(p, "toorainekulu-yle")
    c.locator(".margin-send").click()
    expect(c.locator(".margin-waits")).to_have_text("Hind 6,20 € ootab teise inimese kinnitust.")
    expect(c.locator(".margin-send")).to_have_count(0)
    expect(card(p, "Suur pitsa").locator(".margin-price")).to_have_value("9,90")

    approve(p.srv)
    p.click("#margins-refresh")
    expect(card(p, "Juustupitsa")).to_have_count(0)
    expect(p.locator(f"#margins-rest [data-product='{p.offers['Juustupitsa']}']")).to_contain_text("6,20 €")


def test_a_price_left_as_it_is_speaks_up_again_only_when_it_gets_worse(m):
    p = m
    api(p.srv, "PUT", "/api/v1/pricing/cost-limits", {"limit_bp": 1900})
    open_margins(p)
    c = card(p, "Juustupitsa")
    c.locator(".margin-keep").click()
    expect(p.locator("#margins")).to_contain_text("Selle toote oma piir on nüüd 20 %")
    expect(card(p, "Juustupitsa")).to_have_count(0)
    shot(p, "toorainekulu-oma-piir")
    p.buy(1, 8_10)
    p.click("#margins-refresh")
    expect(card(p, "Juustupitsa")).to_contain_text("Piir 20 % (oma piir)")
    api(p.srv, "PUT", "/api/v1/pricing/cost-limits", {"limit_bp": 5000, "product_id": p.offers["Juustupitsa"]})
    p.click("#margins-refresh")
    p.locator(f"#margins-rest [data-product='{p.offers['Juustupitsa']}'] .margin-own-off").click()
    expect(card(p, "Juustupitsa")).to_contain_text("Piir 19 %.")


def test_a_group_has_its_own_limit_and_a_wrong_number_is_said_at_its_field(m):
    p = m
    open_margins(p)
    p.fill("#cost-limit", "20,5")
    p.click("#cost-limit-save")
    expect(p.locator("#cost-limit")).to_have_attribute("aria-invalid", "true")
    expect(p.locator("#cost-limit")).to_be_focused()
    p.click("#group-limits > summary")
    pizza = p.get_by_label("Pitsad, %")
    pizza.fill("0")
    p.click("#group-limits-save")
    expect(pizza).to_have_attribute("aria-invalid", "true")
    pizza.fill("10")
    p.click("#group-limits-save")
    expect(card(p, "Suur pitsa")).to_contain_text("Piir 10 % (Pitsad)")
    expect(p.locator("#cost-limit")).to_have_value("20,5")               # typed elsewhere, still there
    pizza.fill("")
    p.click("#group-limits-save")
    expect(p.locator("#margins-over")).to_have_count(0)


def test_missing_prices_are_named(m):
    p = m
    salt = api(p.srv, "POST", "/api/v1/inventory/items", {"name": "Trühvel", "kind": "ingredient", "uom": "kg"})["id"]
    api(p.srv, "POST", "/api/v1/inventory/recipes", {"product_id": p.offers["Suur pitsa"], "valid_from": "2026-02-01",
                                                     "lines": [{"item_id": salt, "qty_micro": 1000}]})
    open_margins(p)
    expect(p.locator("#margins-no-price")).to_contain_text("Suur pitsa: ostuhind puudub (Trühvel)")
    expect(p.locator("#margins-no-recipe > summary")).to_contain_text("Retsepti või laokaubata tooted")
    shot(p, "toorainekulu-puudu")
