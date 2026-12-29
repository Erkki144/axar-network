"""Quantities in grams and millilitres (24.12). The stock stays in kg / l; the server is unchanged.

18 g of coffee at € 15,00/kg = € 0,27; 200 ml of milk at € 1,00/l = € 0,20: a cup costs € 0,47."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from test_cashier_ui import add, open_drawer, pay, wait_quote
from test_exact_quantity_ui import get
from test_inventory_ui import open_inventory, open_till, page  # noqa: F401  (fixture)


def buy(p, no, goods):
    """goods = [(name, uom, quantity, net)]; one supplier."""
    p.click("#new-invoice")
    p.select_option("#inv-supplier", "new")
    p.fill("#inv-new-supplier", f"Tarnija {no}")
    p.fill("#inv-no", no)
    for i, (name, uom, qty, net) in enumerate(goods):
        if i:
            p.click("#inv-add-line")
        line = p.locator(".inv-line").nth(i)
        line.locator(".inv-item").select_option("new")
        line.locator(".inv-new-item").fill(name)
        line.locator(".inv-new-uom").select_option(uom)
        line.locator(".inv-qty").fill(qty)
        line.locator(".inv-net").fill(net)
    p.click("#inv-save")
    p.locator(f"tr[data-doc='{no}'] .inv-post").click()
    expect(p.locator(f"tr[data-doc='{no}']").first).to_contain_text("Kinnitatud")


def stock(srv):
    return {x["name"]: x["qty_micro"] for x in get(srv, "stock")}


def test_recipe_in_grams_and_millilitres_takes_the_right_stock(page):  # noqa: F811
    p = page
    open_inventory(p)
    buy(p, "G-1", [("Kohvioad", "kg", "10", "150,00"), ("Piim", "l", "10", "10,00"), ("Tops", "pcs", "100", "10,00")])
    p.locator('[data-tab="recipes"]').click()
    p.locator("button.inv-offer[data-offer='Cappuccino']").click()
    for i, (name, unit, qty) in enumerate((("Kohvioad (kg)", "g", "18"), ("Piim (l)", "ml", "200"))):
        if i:
            p.click("#recipe-add")
        row = p.locator("#recipe-lines .recipe-line").nth(i)
        expect(row.locator(".recipe-unit")).to_be_hidden()               # no goods chosen, no unit yet
        row.locator(".inv-item").select_option(label=name)
        expect(row.locator(".recipe-unit option:checked")).to_have_text(unit)
        row.locator(".inv-qty").fill(qty)
    expect(p.locator("#cost-per-portion")).to_have_text("0,47 €")
    first = p.locator("#recipe-lines .recipe-line").first
    first.locator(".inv-qty").fill("18,0001")                               # finer than the stock ledger holds
    p.click("#recipe-save")
    expect(p.locator("#recipe-editor")).to_contain_text("ei ole kogus")
    first.locator(".inv-qty").fill("18")
    first.locator(".recipe-unit").select_option("base")                  # the number stays, its meaning is shown
    expect(p.locator("#recipe-cost")).to_contain_text("18 kg")
    first.locator(".recipe-unit").select_option("small")
    expect(p.locator("#cost-per-portion")).to_have_text("0,47 €")
    p.click("#recipe-add")                                               # pieces have no smaller unit
    cup = p.locator("#recipe-lines .recipe-line").nth(2)
    cup.locator(".inv-item").select_option(label="Tops (tk)")
    expect(cup.locator(".recipe-unit")).to_be_hidden()
    cup.locator(".inv-qty").fill("1")
    p.click("#recipe-save")
    expect(p.locator("#recipe-editor")).to_contain_text("Kehtiv versioon 1")
    rows = p.locator("#recipe-lines .recipe-line")
    assert [r.locator(".inv-qty").input_value() for r in rows.all()] == ["18", "200", "1"]

    open_till(p)
    open_drawer(p)
    add(p, "Cappuccino", 2)
    wait_quote(p)
    pay(p, "20,00")
    for _ in range(40):
        if stock(p.srv)["Kohvioad"] != 10_000_000:
            break
        p.wait_for_timeout(250)
    assert stock(p.srv) == {"Kohvioad": 9_964_000, "Piim": 9_600_000, "Tops": 98_000_000}


# Hold every cost answer until the test lets it go, in the order it chooses.
HOLD = """() => {
  window.held = []; const real = window.fetch;
  window.fetch = async (url, opts) => {
    const res = await real(url, opts);
    if (String(url).includes('/recipes/preview')) await new Promise((go) => window.held.push(go));
    return res;
  };
}"""


@pytest.mark.parametrize("batch", [False, True])
def test_a_slow_cost_answer_never_replaces_a_newer_one(page, batch):  # noqa: F811
    """AION review 24.12 (F59): 18 g, then the unit becomes kg. The answer for 18 g arrives last."""
    p = page
    open_inventory(p)
    buy(p, "G-4", [("Kohvioad", "kg", "10", "150,00")])
    if batch:
        p.locator('[data-tab="production"]').click()
        p.select_option("#prod-item", "new")
        p.fill("#prod-new-name", "Kohvisegu")
        p.click("#prod-new-save")
        rows, cost, old, new = "#prod-lines", "#prod-cost", "0,27", "270,00"
        p.fill("#prod-yield", "1")
    else:
        p.locator('[data-tab="recipes"]').click()
        p.locator("button.inv-offer[data-offer='Cappuccino']").click()
        rows, cost, old, new = "#recipe-lines", "#recipe-cost", "0,27", "270,00"
    row = p.locator(f"{rows} .recipe-line").first
    row.locator(".inv-item").select_option(label="Kohvioad (kg)")
    unit = row.locator(".recipe-unit")
    unit.select_option("small")
    row.locator(".inv-qty").fill("18")
    expect(p.locator(cost)).to_contain_text(f"{old} €")
    p.evaluate(HOLD)
    row.locator(".inv-qty").fill("018")                      # the same 18 g, asked again
    p.wait_for_function("window.held.length === 1")
    unit.select_option("base")
    expect(p.locator(cost)).to_have_text("Arvutan omahinda…")   # the old sum is not left standing
    p.wait_for_function("window.held.length === 2")
    p.evaluate("window.held[1]()")
    expect(p.locator(cost)).to_contain_text(f"{new} €")
    p.evaluate("window.held[0]()")
    p.wait_for_timeout(300)
    expect(p.locator(cost)).to_contain_text(f"{new} €")
    expect(p.locator(cost)).not_to_contain_text(f" {old} €")


def test_write_off_and_pack_size_in_grams(page):  # noqa: F811
    p = page
    open_inventory(p)
    buy(p, "G-2", [("Juust", "kg", "2", "20,00")])
    # a 500 g pack made on the invoice line, three bought
    p.click("#new-invoice")
    p.select_option("#inv-supplier", label="Tarnija G-2")
    p.fill("#inv-no", "G-3")
    line = p.locator(".inv-line").first
    line.locator(".inv-item").select_option(label="Juust (kg)")
    expect(line.locator(".inv-new-pack-unit")).to_be_hidden()
    line.locator(".inv-unit").select_option("new-pack")
    line.locator(".inv-new-pack").fill("Pakk 500 g")
    line.locator(".inv-new-pack-unit").select_option("small")
    expect(line.locator(".inv-new-pack-size")).to_have_attribute("placeholder", "Mitu g on pakis")
    line.locator(".inv-new-pack-size").fill("500")
    line.locator(".inv-qty").fill("3")
    expect(line.locator(".inv-qty-hint")).to_have_text("= 1,5 kg")
    line.locator(".inv-net").fill("15,00")
    p.click("#inv-save")
    p.locator("tr[data-doc='G-3'] .inv-post").click()
    expect(p.locator("tr[data-doc='G-3']").first).to_contain_text("Kinnitatud")
    assert stock(p.srv) == {"Juust": 3_500_000}
    # a 7,5 g pack on the stock card
    p.locator('[data-tab="stock"]').click()
    p.locator('button[aria-label="Laokaart: Juust"]').click()
    p.click("#inv-packs summary")
    f = p.locator("#inv-packs")
    f.locator("form input").nth(0).fill("Näidis")
    f.locator("form input").nth(1).fill("7,5")
    expect(p.locator(".inv-pack-form .unit-echo")).to_have_text("= 7500 g")      # the slip is visible
    p.select_option("#pack-unit", "small")
    expect(p.locator(".inv-pack-form .unit-echo")).to_have_text("= 0,0075 kg")
    p.click("#pack-add")
    expect(p.locator("#inv-packs li[data-pack='Näidis']")).to_contain_text("Näidis = 7,5 g")
    # 250 g spoiled
    p.locator('[data-tab="writeoffs"]').click()
    p.select_option("#wo-item", label="Juust (kg)")
    expect(p.locator("#wo-unit")).to_have_value("base")
    p.fill("#wo-qty", "250")
    expect(p.locator(".writeoff-form .unit-echo")).to_have_text("= 250000 g")
    p.select_option("#wo-unit", "small")
    expect(p.locator(".writeoff-form .unit-echo")).to_have_text("= 0,25 kg")
    p.click("#wo-save")
    expect(p.locator("#inv-body")).to_contain_text("Maha kantud: Juust 0,25 kg (2,50 €)")
    assert stock(p.srv) == {"Juust": 3_250_000}


@pytest.mark.parametrize("small", [False, True])
def test_every_quantity_survives_the_input_field(page, small):  # noqa: F811
    """parseQtyIn(inputQty(x)) === x for both units, over the edges and a fixed spread of values."""
    page.goto(f"{page.srv.base}/office/")
    bad = page.evaluate("""async (small) => {
        const app = [...document.scripts].find((x) => x.src.includes('app.mjs')).src;
        const m = await import(new URL('./inventory.mjs', app).href);
        const xs = [1, 999, 1000, 1001, 7500, 999999, 1000000, 1000001, 123456789, 1e12];
        for (let i = 1, v = 7; i < 2000; i++) { v = (v * 48271) % 2147483647; xs.push(v); }
        const max = small ? 1e9 * 1000 : 1e9 * 1e6;
        return xs.filter((x) => x < max && m.parseQtyIn(m.inputQty(x, small), small) !== x);
    }""", small)
    assert bad == []
