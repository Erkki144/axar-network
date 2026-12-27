"""Where goods are used: seen from the goods and from the stock card, corrected there, swapped for other goods."""

from __future__ import annotations

from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_stock_forms_ui import add_goods, api, invoice, tab
from test_stock_order_ui import shot

INV = "/api/v1/inventory"


def recipes(p):
    """Potatoes in two offers and in the soup base; beetroot in one of the offers already."""
    ids = {x["name"]: x["id"] for x in api(p, f"{INV}/items")[1]}
    offers = [x for x in api(p, f"{INV}/offers")[1]][:2]
    for body in ({"product_id": offers[0]["id"], "lines": [{"item_id": ids["Kartul"], "qty_micro": 200_000}, {"item_id": ids["Peet"], "qty_micro": 50_000}]},
                 {"product_id": offers[1]["id"], "lines": [{"item_id": ids["Kartul"], "qty_micro": 1_500_000}]},
                 {"output_item_id": ids["Supipõhi"], "yield_micro": 10_000_000, "lines": [{"item_id": ids["Kartul"], "qty_micro": 2_000_000}]}):
        assert api(p, f"{INV}/recipes", {**body, "valid_from": "2026-01-01"})[0] == 201
    return ids, [x["name"] for x in offers]


def start(p):
    open_inventory(p)
    add_goods(p, "Kartul", "Peet", "Supipõhi")
    add_goods(p, "Kartulikott", uom="pcs")
    return recipes(p)


def show(p, name="Kartul"):
    tab(p, "items")
    p.get_by_role("button", name=f"Kus kasutatakse: {name}", exact=True).click()


def row(p, name):
    return p.locator(f"tr[data-recipe='{name}']")


def test_seen_corrected_and_swapped(page):  # noqa: F811
    p = page
    ids, (a, b) = start(p)
    show(p, "Kartulikott")
    expect(p.locator("#inv-body")).to_contain_text("ei kasuta ükski retsept")
    p.click("#use-back")
    show(p)
    expect(p.locator(".use-lines tbody tr")).to_have_count(3)
    expect(row(p, a).locator(".use-qty")).to_have_value("200")          # grams, as in the recipe itself
    expect(row(p, b).locator(".use-qty")).to_have_value("1,5")
    expect(row(p, "Supipõhi")).to_contain_text("partii, millest valmib 10 kg")
    expect(row(p, a)).to_contain_text("ühes portsjonis")
    expect(p.locator(".use-tick").first).to_be_hidden()
    p.click("#use-save")
    expect(p.locator("#use-msg")).to_contain_text("Midagi ei ole muudetud")
    shot(p, "use-list")

    row(p, a).locator(".use-qty").fill("250")                          # only the quantity, only here
    expect(row(p, a)).to_contain_text("Seni 200 g")
    p.click("#use-back")
    expect(p.locator("#use-msg")).to_contain_text("salvestamata")
    p.click("#use-save")
    expect(p.locator("#use-msg")).to_contain_text("Muudetud retsepte: 1.")
    expect(row(p, a).locator(".use-qty")).to_have_value("250")

    p.select_option("#use-to", label="Peet (kg)")
    expect(row(p, a)).to_contain_text("Peet on selles juba 50 g; kokku tuleb 300 g")
    row(p, b).get_by_role("checkbox").uncheck()
    shot(p, "use-swap")
    p.click("#use-save")
    expect(p.locator("#use-msg")).to_contain_text("Vahetatud: Kartul → Peet. Muudetud retsepte: 2.")
    expect(p.locator(".use-lines tbody tr")).to_have_count(1)
    p.click("#use-back")
    show(p, "Peet")
    expect(p.locator(".use-lines tbody tr")).to_have_count(2)
    expect(row(p, a).locator(".use-qty")).to_have_value("300")
    p.get_by_role("button", name=f"Ava retsept: {a}").click()          # the whole recipe is one press away
    expect(p.locator("#recipe-editor")).to_contain_text(a)
    expect(p.locator("#recipe-lines .recipe-line")).to_have_count(1)


def test_another_unit_is_asked_for_and_a_recipe_does_not_take_itself(page):  # noqa: F811
    p = page
    ids, (a, b) = start(p)
    show(p)
    p.select_option("#use-to", label="Supipõhi (kg)")
    expect(row(p, "Supipõhi").get_by_role("checkbox")).to_be_disabled()
    expect(row(p, "Supipõhi")).to_contain_text("See ongi kaup, mida siin tehakse")
    p.select_option("#use-to", label="Kartulikott (tk)")
    expect(row(p, a).locator(".use-qty")).to_have_value("")
    expect(row(p, a)).to_contain_text("Seni 200 g")
    p.click("#use-save")
    expect(p.locator("#use-msg")).to_contain_text("kogus puudub")
    for name in (a, b, "Supipõhi"):                                    # Enter goes down the list
        expect(p.locator(".use-qty:focus")).to_have_count(1)
        p.locator(".use-qty:focus").fill("2")
        p.keyboard.press("Enter")
    expect(p.locator("#use-save")).to_be_focused()
    p.click("#use-save")
    expect(p.locator("#use-msg")).to_contain_text("Muudetud retsepte: 3.")
    assert {x["qty_micro"] for x in api(p, f"{INV}/items/{ids['Kartulikott']}/used-in")[1]["recipes"]} == {2_000_000}


def test_somebody_changed_a_recipe_meanwhile(page):  # noqa: F811
    p = page
    ids, (a, b) = start(p)
    show(p)
    row(p, a).locator(".use-qty").fill("210")
    row(p, b).locator(".use-qty").fill("1,6")
    other = [x for x in api(p, f"{INV}/offers")[1] if x["name"] == b][0]["id"]
    api(p, f"{INV}/recipes", {"product_id": other, "valid_from": "2026-01-01", "lines": [{"item_id": ids["Kartul"], "qty_micro": 1_700_000}]})
    p.click("#use-save")
    expect(p.locator("#use-msg")).to_contain_text("muudeti vahepeal")
    expect(row(p, a).locator(".use-qty")).to_have_value("210")          # what was typed for the others stays
    expect(row(p, b).locator(".use-qty")).to_have_value("1,7")
    p.click("#use-save")
    expect(p.locator("#use-msg")).to_contain_text("Muudetud retsepte: 1.")


def test_on_the_stock_card_and_with_goods_made_on_the_way(page):  # noqa: F811
    p = page
    start(p)
    invoice(p, "K-1", "Kartul")
    tab(p, "stock")
    p.get_by_role("button", name="Laokaart: Kartul").click()
    expect(p.locator("#inv-use > summary")).to_have_text("Kus kasutatakse (3)")
    p.click("#inv-use > summary")
    p.click("#recipe-new-item > summary")
    p.fill("#ing-name", "Varajane kartul")
    p.click("#ing-add")
    expect(p.locator("#use-to option:checked")).to_have_text("Varajane kartul (kg)")
    p.click("#use-save")
    expect(p.locator("#use-msg")).to_contain_text("Kartul → Varajane kartul. Muudetud retsepte: 3.")
    expect(p.locator("#inv-use > summary")).to_have_text("Kus kasutatakse (0)")


def test_the_cost_before_and_after_is_seen_before_saving(page):  # noqa: F811
    p = page
    ids, (a, b) = start(p)
    invoice(p, "K-1", "Kartul")                                         # 2 euros a kilo
    show(p)
    expect(row(p, b).locator(".use-cost")).to_contain_text("Omahind 3,00 €")
    expect(row(p, "Supipõhi").locator(".use-cost")).to_have_text("Omahind 0,40 €/kg")
    expect(row(p, a).locator(".use-cost")).to_contain_text("Peet: ostuhinda veel ei ole")
    p.select_option("#use-to", label="Peet (kg)")
    expect(row(p, b).locator(".use-cost")).to_contain_text("Peet: ostuhinda veel ei ole")
    p.click("#use-cancel")
    p.click("#use-back")
    invoice(p, "P-1", "Peet", net="50,00")                              # 5 euros a kilo
    show(p)
    p.select_option("#use-to", label="Peet (kg)")
    expect(row(p, b).locator(".use-cost")).to_contain_text("Omahind 3,00 € → 7,50 €, toorainekulu ")
    row(p, b).locator(".use-qty").fill("1")
    expect(row(p, b).locator(".use-cost")).to_contain_text("Omahind 3,00 € → 5,00 €")
    row(p, b).locator(".use-qty").fill("")
    expect(row(p, b).locator(".use-cost")).to_have_text("")
    expect(row(p, "Supipõhi").locator(".use-cost")).to_have_text("Omahind 0,40 €/kg → 1,00 €/kg")
    row(p, b).locator(".use-qty").fill("1")
    expect(row(p, b).locator(".use-cost")).to_contain_text("Omahind 3,00 € → 5,00 €")
    shot(p, "use-cost")
