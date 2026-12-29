"""Allergens: one of the goods after another is ticked; an offer says what it contains, or that nobody knows yet."""

from __future__ import annotations

import os

import pytest
from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_phone_tables_ui import KG, send
from test_stock_forms_ui import add_goods, api, tab

HAS, OPEN = 1, 2       # the columns „Sisaldab“ and „Kontrollimata“


def shot(p, name):
    if os.environ.get("AXAR_SHOTS"):
        p.screenshot(path=f"{os.environ['AXAR_SHOTS']}/{name}.png", full_page=True)


def tick(p, name):
    p.locator(".alg-tick", has_text=name).click()


@pytest.fixture
def soup(page):  # noqa: F811
    """A soup of cream, potato and salt; the butter is in no recipe."""
    p = page
    open_inventory(p)
    add_goods(p, "Koor", "Kartul", "Sool", "Või")
    ids = {x["name"]: x["id"] for x in api(p, "/api/v1/inventory/items")[1]}
    offer = next(o["id"] for o in api(p, "/api/v1/inventory/offers")[1] if o["name"] == "Päevasupp")
    send(p, "recipes", {"product_id": offer, "valid_from": "2026-01-01",
                        "lines": [{"item_id": ids[n], "qty_micro": KG // 10} for n in ("Koor", "Kartul", "Sool")]})
    tab(p, "allergens")
    return p


def cell(p, n):
    return p.locator("tr[data-product='Päevasupp'] td").nth(n)


def chosen(p):
    return p.locator("#alg-item option:checked")


def test_goods_one_after_another_and_what_the_offer_contains(soup):
    p = soup
    expect(chosen(p)).to_have_text("Kartul")                           # goods in recipes come first
    expect(cell(p, HAS)).to_have_text("Ei tea veel.")
    expect(cell(p, OPEN)).to_have_text("Kartul, Koor, Sool")
    p.click("#alg-save")                                               # nothing ticked is not an answer
    expect(p.locator("#alg-msg")).to_contain_text("Ei sisalda ühtegi")
    p.click("#alg-none")
    expect(p.locator("#alg-msg")).to_contain_text("Kartul: ei sisalda ühtegi")
    expect(chosen(p)).to_have_text("Koor")                             # the next one is open by itself
    tick(p, "piim")
    p.click("#alg-none")                                               # one or the other
    expect(p.locator("#alg-msg")).to_contain_text("Mõni allergeen on märgitud")
    p.select_option("#alg-item", label="Sool")                         # ticks are not lost or carried to other goods
    expect(chosen(p)).to_have_text("Koor")
    expect(p.locator("#alg-msg")).to_contain_text("„Koor“ on salvestamata")
    p.click("#alg-save")
    expect(chosen(p)).to_have_text("Sool")
    expect(p.locator(".alg-tick input:checked")).to_have_count(0)
    expect(cell(p, HAS)).to_have_text("piim Koor")
    expect(cell(p, OPEN)).to_have_text("Sool")
    shot(p, "alg-computer")

    p.select_option("#alg-free", label="gluteen")                      # not sure yet: not offered as free of gluten
    expect(p.locator("tr[data-product='Päevasupp']")).to_be_hidden()
    expect(p.locator("#alg-note")).to_contain_text("Ei tea kindlalt")
    p.click("#alg-none")
    expect(chosen(p)).to_have_text("Või")                              # last, it is in no recipe
    p.select_option("#alg-free", label="gluteen")
    expect(p.locator("tr[data-product='Päevasupp']")).to_be_visible()
    p.select_option("#alg-free", label="piim")
    expect(p.locator("tr[data-product='Päevasupp']")).to_be_hidden()
    tick(p, "piim")
    p.click("#alg-save")
    expect(p.locator("#alg-msg")).to_contain_text("Kõik kaubad on kontrollitud")

    p.select_option("#alg-item", label="Koor")                         # a mistake is corrected, or the check taken back
    expect(p.locator(".alg-tick input:checked")).to_have_count(1)
    p.click("#alg-back")
    expect(p.locator("#alg-msg")).to_contain_text("Koor: kontrollimata")
    expect(cell(p, OPEN)).to_have_text("Koor")


def test_a_second_press_does_not_answer_for_the_next_goods(soup):
    p = soup
    expect(chosen(p)).to_have_text("Kartul")
    p.evaluate("""() => { document.querySelector('#alg-none').click();
      new MutationObserver((_, o) => { const b = document.querySelector('#alg-none');
        if (document.querySelector('#alg-item').selectedOptions[0].text === 'Koor') { o.disconnect(); b.click(); window.pressed = true; } })
        .observe(document.querySelector('#inv-body'), { childList: true }); }""")
    p.wait_for_function("() => window.pressed")
    expect(p.locator("#alg-none")).to_be_enabled()
    assert [x["name"] for x in api(p, "/api/v1/inventory/allergens")[1]["goods"] if x["allergens"] == []] == ["Kartul"]


def test_the_phone_shows_it_all_and_keeps_what_is_not_saved(soup):
    p = soup
    p.click("#alg-none")
    expect(chosen(p)).to_have_text("Koor")
    p.set_viewport_size({"width": 390, "height": 844})
    small = p.evaluate("""() => [...document.querySelectorAll('.alg-tick, #alg-form button, #alg-form select, #alg-q, #alg-free')]
      .filter((x) => x.offsetParent && x.getBoundingClientRect().height < 48).map((x) => x.id || x.textContent)""")
    wide = p.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
    shot(p, "alg-phone")
    assert (small, wide) == ([], 0)
    expect(cell(p, OPEN)).to_be_visible()
    # what is not ticked yet is kept while the person looks at another tab
    tick(p, "piim")
    tab(p, "items")
    tab(p, "allergens")
    expect(p.locator(".alg-tick input:checked")).to_have_count(1)
