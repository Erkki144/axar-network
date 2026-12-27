"""The loss of an ingredient: written once beside the quantity, seen in what stock gives, kept when the recipe is opened again."""

from __future__ import annotations

import os

import pytest
from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_stock_forms_ui import add_goods, api, tab


@pytest.mark.parametrize("width", [1280, 390])
def test_peeled_potatoes(page, width):  # noqa: F811
    p = page
    open_inventory(p)
    add_goods(p, "Kartul", "Sool")
    p.set_viewport_size({"width": width, "height": 844})
    tab(p, "recipes")
    p.click(".inv-offer[data-offer='Päevasupp']")
    row = p.locator("#recipe-lines .recipe-line").first
    row.locator(".inv-item").select_option(label="Kartul (kg)")
    row.locator(".inv-qty").fill("200")
    row.locator(".inv-loss").fill("95")
    p.click("#recipe-save")
    expect(p.locator("#recipe-editor .dialog-error")).to_contain_text("Kartul: kadu „95“ ei sobi")
    expect(row.locator(".inv-loss")).to_be_focused()
    row.locator(".inv-loss").fill("20 %")
    expect(p.locator("#recipe-editor .dialog-error")).to_have_text("")
    boxes = [row.locator(x).bounding_box() for x in (".inv-qty", ".recipe-unit", ".inv-loss", ".qty-btn")]
    assert max(b["y"] + b["height"] for b in boxes) - min(b["y"] for b in boxes) < 60, "quantity, unit and loss stand on one line"
    expect(p.locator("#recipe-cost tbody tr").first).to_contain_text("250 g")
    for figure in ("#cost-per-portion", "#food-cost", "#margin"):
        expect(p.locator(figure)).to_have_text("—")                    # nobody has bought potatoes: no cost is made up
    row.locator(".inv-loss").press("Enter")                            # the next ingredient, without the mouse
    last = p.locator("#recipe-lines .recipe-line").last
    last.locator(".inv-item").select_option(label="Sool (kg)")
    last.locator(".inv-qty").fill("5")
    assert p.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth") == 0
    if os.environ.get("AXAR_SHOTS"):
        p.wait_for_timeout(500)
        p.screenshot(path=f"{os.environ['AXAR_SHOTS']}/loss-{width}.png", full_page=True)
    p.click("#recipe-save")
    expect(p.locator("#recipe-editor")).to_contain_text("Kehtiv versioon 1")
    expect(row.locator(".inv-qty")).to_have_value("200")                # what the person wrote, not what stock gives
    expect(row.locator(".inv-loss")).to_have_value("20")
    expect(last.locator(".inv-loss")).to_have_value("")
    offer = next(o["id"] for o in api(p, "/api/v1/inventory/offers")[1] if o["name"] == "Päevasupp")
    assert [x["qty_micro"] for x in api(p, f"/api/v1/inventory/recipes?product_id={offer}")[1]["lines"]] == [250_000, 5_000]

    tab(p, "items")
    p.click("[aria-label='Kus kasutatakse: Kartul']")
    expect(p.locator("tr", has_text="Päevasupp")).to_contain_text("koos kaoga 20 %")
