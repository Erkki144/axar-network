"""A saved quantity comes back into its input field exactly.

Found 24.12: the office cut quantities to three decimals when it filled an input. 7.5 g of coffee
(0,0075 kg) reopened as 0,007, and saving the untouched recipe stored 7 g. The same helper filled the
batch recipe, its yield and a saved stock count. A quantity has up to six decimals (micro units)."""

from __future__ import annotations

import httpx
from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)

MGR = {"X-Tenant-ID": "demo", "X-Cashier-ID": "kassa1", "X-Role": "manager"}


def get(srv, path):
    r = httpx.get(f"{srv.base}/api/v1/inventory/{path}", headers=MGR, timeout=5)
    assert r.status_code == 200, r.text
    return r.json()


def buy_coffee(p, qty):
    p.click("#new-invoice")
    p.select_option("#inv-supplier", "new")
    p.fill("#inv-new-supplier", "Röstikoda OÜ")
    p.fill("#inv-no", "K-1")
    line = p.locator(".inv-line").first
    line.locator(".inv-item").select_option("new")
    line.locator(".inv-new-item").fill("Kohvioad")
    line.locator(".inv-qty").fill(qty)
    line.locator(".inv-net").fill("150,00")
    p.click("#inv-save")
    p.locator("tr[data-doc='K-1'] .inv-post").click()
    expect(p.locator("tr[data-doc='K-1']").first).to_contain_text("Kinnitatud")


def test_resaving_an_untouched_recipe_keeps_every_gram(page):  # noqa: F811
    p = page
    open_inventory(p)
    buy_coffee(p, "10")
    p.locator('[data-tab="recipes"]').click()
    p.locator("button.inv-offer[data-offer='Cappuccino']").click()
    row = p.locator("#recipe-lines .recipe-line").first
    row.locator(".inv-item").select_option(label="Kohvioad (kg)")
    row.locator(".recipe-unit").select_option("base")
    row.locator(".inv-qty").fill("0,0075")
    expect(p.locator("#recipe-cost")).to_contain_text("7,5 g")          # the preview shows it whole too
    offer = next(o["id"] for o in get(p.srv, "offers") if o["name"] == "Cappuccino")
    for version in (1, 2):                                              # 2 = saved again, nothing touched
        p.click("#recipe-save")
        expect(p.locator("#recipe-editor")).to_contain_text(f"Kehtiv versioon {version}")
        expect(p.locator("#recipe-lines .recipe-line .inv-qty").first).to_have_value("7,5")
        expect(p.locator("#recipe-lines .recipe-unit").first).to_have_value("small")
        assert [x["qty_micro"] for x in get(p.srv, f"recipes?product_id={offer}")["lines"]] == [7500]


def test_resaving_a_batch_recipe_keeps_ingredient_and_yield(page):  # noqa: F811
    p = page
    open_inventory(p)
    buy_coffee(p, "10")
    p.locator('[data-tab="production"]').click()
    p.select_option("#prod-item", "new")
    p.fill("#prod-new-name", "Kohvikontsentraat")
    p.select_option("#prod-new-uom", "l")
    p.click("#prod-new-save")
    row = p.locator("#prod-lines .recipe-line").first
    row.locator(".inv-item").select_option(label="Kohvioad (kg)")
    row.locator(".inv-qty").fill("1,000001")                               # the smallest step there is
    p.fill("#prod-yield", "1234,5678")
    out = next(x["id"] for x in get(p.srv, "items") if x["name"] == "Kohvikontsentraat")
    for version in (1, 2):
        p.click("#prod-recipe-save")
        expect(p.locator("#prod-editor")).to_contain_text(f"Kehtiv versioon {version}")
        expect(p.locator("#prod-yield")).to_have_value("1234,5678")
        saved = get(p.srv, f"recipes?output_item_id={out}")
        assert ([x["qty_micro"] for x in saved["lines"]], saved["yield_micro"]) == ([1_000_001], 1_234_567_800)


def test_resaving_a_stock_count_keeps_the_counted_quantity(page):  # noqa: F811
    p = page
    open_inventory(p)
    buy_coffee(p, "10")
    p.locator('[data-tab="counts"]').click()
    p.click("#cnt-new")
    field = p.locator("tr", has_text="Kohvioad").locator(".cnt-qty")
    field.fill("9,9875")
    p.click("#cnt-save")
    for _ in range(2):                                                  # leave, come back, save again
        p.click("#cnt-back")
        p.locator(".cnt-open").first.click()
        expect(field).to_have_value("9,9875")
        p.click("#cnt-save")
        p.wait_for_function("() => !document.querySelector('#cnt-save')?.disabled")
    count = get(p.srv, "counts")[0]["id"]
    line = next(x for x in get(p.srv, f"counts/{count}")["lines"] if x["name"] == "Kohvioad")
    assert line["counted_qty_micro"] == 9_987_500
