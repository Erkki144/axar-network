"""Owner 28.12: on a product's card every place has its own row: what it costs there now and what it will cost.

The whole way: the office writes one place's price, a second person approves, that place's till shows it at once and
the other place keeps the base price; then the place goes back to the base price.
"""

from __future__ import annotations

import os

import pytest
from playwright.sync_api import expect

from test_catalog_ui import pending, second, shop, tile  # noqa: F401 - fixture


@pytest.fixture(params=[(1280, 800), (390, 844)], ids=["computer", "phone"])
def card(shop, request):  # noqa: F811
    shop.set_viewport_size({"width": request.param[0], "height": request.param[1]})
    return open_card(shop)


def open_card(p, name="Cappuccino"):
    p.goto(f"{p.srv.base}/office/")
    p.click("#office-tab-catalog")
    p.locator(".cat-open", has_text=name).click()
    expect(p.locator("#cat-prices")).to_be_visible()
    return p


def shot(p, name):
    if os.environ.get("AXAR_SHOTS"):
        p.locator("#cat-card").screenshot(path=f"{os.environ['AXAR_SHOTS']}/{name}-{p.viewport_size['width']}.png")


def place(p, name):
    return p.locator("#cat-prices tr[data-list]", has_text=name).first


def approve_all(p):
    for v in pending(p.srv):
        second(p.srv, "POST", f"/api/v1/pricing/prices/{v['id']}/approve", {})


def till_price(p, register):
    p.goto(f"{p.srv.base}/one/?kassa={register}")
    p.wait_for_selector("#product-grid .product")
    return tile(p, "Cappuccino")


def test_one_place_has_its_own_price_and_goes_back(card):
    p = card
    sadam = place(p, "Sadama kohvik")
    expect(sadam).to_contain_text("3,30 €põhihind")
    sadam.locator(".cat-new-price").fill("3,90")
    expect(sadam.locator(".price-mode")).to_have_value("own")                 # typing a price is choosing an own price
    shot(p, "hind")
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    p.click("#price-submit")
    expect(p.locator("#price-msg")).to_contain_text("Esitatud 1 hind.")
    expect(p.locator("#cat-pending")).to_contain_text("Cappuccino · Sadama kohvik: 3,90 €")
    expect(p.locator("#cat-pending")).to_contain_text("praegu 3,30 €")
    expect(place(p, "Sadama kohvik")).to_contain_text("3,30 €")               # nothing is sold at it before the approval
    approve_all(p)
    expect(till_price(p, "SADAM1")).to_contain_text("3,90 €")
    expect(till_price(p, "KASSA1")).to_contain_text("3,30 €")

    open_card(p)
    expect(place(p, "Sadama kohvik")).to_contain_text("3,90 €oma hind")
    place(p, "Sadama kohvik").locator(".price-mode").select_option("base")
    p.fill('#cat-prices tr[data-list="base"] .cat-new-price', "3,50")         # two rows, one press
    p.click("#price-submit")
    expect(p.locator("#cat-pending")).to_contain_text("Sadama kohvik: tagasi põhihinnale")
    approve_all(p)
    expect(till_price(p, "SADAM1")).to_contain_text("3,50 €")
    expect(till_price(p, "KASSA1")).to_contain_text("3,50 €")


def test_not_sold_at_one_place_and_wrong_input_stays_in_its_field(card):
    p = card
    row = place(p, "Sadama kohvik")
    p.click("#price-submit")
    expect(p.locator("#price-msg")).to_contain_text("Ühtegi hinda ei muudetud")
    row.locator(".price-mode").select_option("own")
    expect(row.locator(".cat-new-price")).to_be_focused()
    p.click("#price-submit")
    expect(p.locator("#price-msg")).to_contain_text("Sadama kohvik: kirjuta oma hind")
    row.locator(".cat-new-price").fill("3,9x")
    p.click("#price-submit")
    expect(p.locator("#price-msg")).to_contain_text("vigane hind 3,9x")
    assert pending(p.srv) == []
    row.locator(".price-mode").select_option("none")
    expect(row.locator(".cat-new-price")).to_have_value("")
    p.click("#price-submit")
    expect(p.locator("#cat-pending")).to_contain_text("Sadama kohvik: ei müüda")
    approve_all(p)
    expect(till_price(p, "KASSA1")).to_be_visible()
    expect(till_price(p, "SADAM1")).to_have_count(0)


def test_places_with_a_shared_list_are_one_row_until_they_go_apart(shop):  # noqa: F811
    p, srv = shop, shop.srv
    pl = second(srv, "POST", "/api/v1/pricing/lists", {"name": "Suvi"})["id"]
    for o in second(srv, "GET", "/api/v1/pricing/outlets"):
        second(srv, "PUT", f"/api/v1/pricing/outlets/{o['id']}", {"price_list_id": pl})
    open_card(p)
    row = place(p, "Sadama kohvik")
    expect(row).to_contain_text("ühine hinnakiri „Suvi“")
    shot(p, "yhine")
    row.get_by_role("button", name="Sadama kohvik: oma hinnad").click()
    expect(p.locator("#cat-prices .cat-shared")).to_have_count(0)
    expect(p.locator("#cat-prices tr[data-list]")).to_have_count(3)           # the base and two places
