"""Button audit G8 (15.12): batch production from the office.

Found: the server could produce a batch (ingredients out, the output in at their cost), but the office
had no batch recipe editor and no "Toota" button. Now Ladu > Tootmine: a new finished good, its batch
recipe (2 kg potatoes -> 10 portions), and "Toota" for N batches. Expected numbers from the inputs:
10 kg at € 50.00 net = € 5.00 / kg; 2 batches take 4 kg = € 20.00 and give 20 portions at € 1.00."""

from __future__ import annotations

import os

import httpx
from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)

MGR = {"X-Tenant-ID": "demo", "X-Cashier-ID": "kassa1", "X-Role": "manager"}


def qty(srv, name):
    rows = httpx.get(f"{srv.base}/api/v1/inventory/stock", headers=MGR, timeout=5).json()
    return next((x["qty_micro"] / 1_000_000, x["value_cents"]) for x in rows if x["name"] == name)


def test_batch_recipe_and_produce(page):  # noqa: F811
    p = page
    open_inventory(p)
    p.click("#new-invoice")
    p.select_option("#inv-supplier", "new")
    p.fill("#inv-new-supplier", "Talu OÜ")
    p.fill("#inv-no", "T-1")
    line = p.locator(".inv-line").first
    line.locator(".inv-item").select_option("new")
    line.locator(".inv-new-item").fill("Kartul")
    line.locator(".inv-new-uom").select_option("kg")
    line.locator(".inv-qty").fill("10")
    line.locator(".inv-net").fill("50,00")
    p.click("#inv-save")
    p.locator("tr[data-doc='T-1'] .inv-post").click()
    expect(p.locator("tr[data-doc='T-1']").first).to_contain_text("Kinnitatud")

    p.locator('[data-tab="production"]').click()
    expect(p.locator("#inv-body")).to_contain_text("Partiisid pole veel toodetud")
    p.select_option("#prod-item", "new")
    p.click("#prod-new-save")
    expect(p.locator("#prod-editor")).to_contain_text("Kirjuta valmistoote nimi")
    p.fill("#prod-new-name", "Supp portsjon")
    p.select_option("#prod-new-uom", "pcs")
    p.click("#prod-new-save")
    expect(p.locator("#prod-editor")).to_contain_text("Retsepti veel pole")
    expect(p.locator("#prod-go")).to_have_count(0)                  # no recipe -> nothing to produce
    row = p.locator("#prod-lines .recipe-line").first
    row.locator(".inv-item").select_option(label="Kartul (kg)")
    row.locator(".inv-qty").fill("2")
    p.click("#prod-recipe-save")
    expect(p.locator("#prod-editor")).to_contain_text("Kirjuta, kui palju partiist valmib")
    p.fill("#prod-yield", "10")
    expect(p.locator("#prod-unit-cost")).to_have_text("1,00 €/tk")  # server: 2 kg x € 5 / 10
    p.click("#prod-recipe-save")
    expect(p.locator("#prod-editor")).to_contain_text("Kehtiv versioon 1")

    p.fill("#prod-batches", "0")
    p.click("#prod-go")
    expect(p.locator("#prod-msg")).to_contain_text("täisarv")
    p.fill("#prod-batches", "2")
    p.locator("#prod-go").dblclick()                                 # a double click produces once
    expect(p.locator("#inv-body")).to_contain_text("Toodetud 20 tk Supp portsjon")
    expect(p.locator("#inv-body")).to_contain_text("omahind 20,00 € (1,00 €/tk)")
    expect(p.locator("table.inv-batches tbody tr")).to_have_count(1)
    assert qty(p.srv, "Kartul") == (6.0, 3000)
    assert qty(p.srv, "Supp portsjon") == (20.0, 2000)

    p.reload()                                                       # stored, not just shown
    p.click('[data-tab="invoices"]')
    p.locator('[data-tab="production"]').click()
    batch = p.locator("table.inv-batches tbody tr")
    expect(batch).to_have_count(1)
    first_id = batch.get_attribute("data-batch")
    assert first_id
    expect(batch).to_contain_text("Supp portsjon")
    expect(batch).to_contain_text("20,00 €")
    batch.get_by_text("Laokanded", exact=True).click()
    trace = batch.locator(".batch-stock-entries")
    expect(trace).to_contain_text("Kasutatud retsepti versioon: 1")
    expect(trace.locator("li")).to_have_count(2)
    consumed = trace.locator("li[data-kind='production_consumption']")
    expect(consumed).to_contain_text("Kartul")
    expect(consumed).to_contain_text("−4 kg")
    expect(consumed).to_contain_text("laoväärtuse muutus −20,00 €")
    made = trace.locator("li[data-kind='production_output']")
    expect(made).to_contain_text("Supp portsjon")
    expect(made).to_contain_text("20 tk")
    expect(made).to_contain_text("laoväärtuse muutus 20,00 €")
    p.locator('[data-tab="stock"]').click()
    expect(p.locator("#inv-body")).to_contain_text("Supp portsjon")


    # Make a second batch of the same product on the same day. The stock card
    # must open the exact source, not the latest batch or any name/date match.
    p.locator('[data-tab="production"]').click()
    p.select_option("#prod-item", label="Supp portsjon (tk)")
    p.fill("#prod-batches", "1")
    p.click("#prod-go")
    expect(p.locator("table.inv-batches tbody tr")).to_have_count(2)
    p.locator('[data-tab="stock"]').click()
    stock = p.locator("tr[data-item]").filter(has_text="Kartul").first
    stock.get_by_role("button", name="Laokaart").click()
    consumes = p.locator(".inv-card tr[data-kind='production_consumption']")
    expect(consumes).to_have_count(2)
    consumes.filter(has_text="−4 kg").get_by_text("Tootmispartii", exact=True).click()
    older = p.locator(f".movement-production[data-batch='{first_id}']")
    expect(older).to_contain_text("Retsepti versioon 1")
    expect(older).to_contain_text("Toodetud 20 tk")
    expect(older.locator("li")).to_have_count(2)
    consumes.filter(has_text="−2 kg").get_by_text("Tootmispartii", exact=True).click()
    newer = p.locator(f".movement-production:not([data-batch='{first_id}'])")
    expect(newer).to_contain_text("Toodetud 10 tk")
    p.get_by_role("button", name="← Laoseis").click()
    p.locator("tr[data-item]").filter(has_text="Supp portsjon").first.get_by_role("button", name="Laokaart").click()
    p.locator(".inv-card tr[data-kind='production_output']").filter(has_text="20 tk").get_by_text("Tootmispartii", exact=True).click()
    expect(older).to_contain_text("partii omahind 20,00 €")


def test_a_batch_without_a_price_does_not_claim_a_cost(page):  # noqa: F811
    p = page
    p.set_viewport_size({"width": 390, "height": 844})
    r = httpx.post(p.srv.base + "/api/v1/inventory/items", headers=MGR, timeout=5,
                   json={"sku": "JAHU", "name": "Jahu", "kind": "ingredient", "uom": "kg"})
    assert r.status_code == 201, r.text
    open_inventory(p)
    p.locator('[data-tab="production"]').click()
    p.select_option("#prod-item", "new")
    p.fill("#prod-new-name", "Leib")
    p.select_option("#prod-new-uom", "pcs")
    p.click("#prod-new-save")
    row = p.locator("#prod-lines .recipe-line").first
    row.locator(".inv-item").select_option(label="Jahu (kg)")
    row.locator(".inv-qty").fill("1")
    p.fill("#prod-yield", "4")
    p.click("#prod-recipe-save")
    p.click("#prod-go")
    expect(p.locator("#inv-body")).to_contain_text("omahind teadmata, ostuhind puudub: Jahu")
    expect(p.locator("#inv-body")).to_contain_text("hind puudub")
    expect(p.locator("#inv-body")).not_to_contain_text("0,00 €")
    if os.environ.get("AXAR_SHOTS"):
        p.locator("#prod-done, .pay-state").first.scroll_into_view_if_needed()
        p.screenshot(path=f"{os.environ['AXAR_SHOTS']}/no-price-390.png")
