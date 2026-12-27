"""PRODUCT CORE S2 in the browser: check what arrived before it goes into stock.

1) An invoice saved with "Kontrolli kaup" ticked cannot be posted until every line is checked.
2) Potatoes: 4 bags on paper, 3 arrived (short). Milk: 10 l on paper, 8 good, 2 broken (damaged,
   note required). Posting takes 75 kg and 8 l into stock - not the paper figures.
3) The posted invoice shows the claim: what is missing or broken, and its value (-102,00 EUR).
4) "Kõik ülejäänud OK" checks every open line at once.
"""

from __future__ import annotations

import httpx
from playwright.sync_api import expect

from conftest import HEADERS
from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_item_packs_ui import new_invoice


def seed(srv):
    h = {**HEADERS, "X-Role": "manager"}
    potato = httpx.post(f"{srv.base}/api/v1/inventory/items", headers=h, json={
        "sku": "KARTUL", "name": "Kartul", "kind": "ingredient", "uom": "kg"}).json()["id"]
    milk = httpx.post(f"{srv.base}/api/v1/inventory/items", headers=h, json={
        "sku": "PIIM", "name": "Piim", "kind": "ingredient", "uom": "l"}).json()["id"]
    httpx.post(f"{srv.base}/api/v1/inventory/suppliers", headers=h, json={"code": "TALU", "name": "Talu OÜ"})
    bag = httpx.post(f"{srv.base}/api/v1/inventory/items/{potato}/packs", headers=h, json={
        "name": "Kott 25 kg", "qty_micro": 25_000_000}).json()["id"]
    return potato, milk, bag


def fill_invoice(p, no, potato, milk, bag, review=True):
    new_invoice(p, no)
    p.select_option("#inv-supplier", label="Talu OÜ")
    if review:
        p.check("#inv-review")
    line = p.locator(".inv-line").nth(0)
    line.locator(".inv-item").select_option(str(potato))
    expect(line.locator(f".inv-unit option[value='{bag}']")).to_have_count(1)
    line.locator(".inv-unit").select_option(str(bag))
    line.locator(".inv-qty").fill("4")
    line.locator(".inv-net").fill("400,00")
    p.click("#inv-add-line")
    line = p.locator(".inv-line").nth(1)
    line.locator(".inv-item").select_option(str(milk))
    line.locator(".inv-qty").fill("10")
    line.locator(".inv-net").fill("10,00")
    p.click("#inv-save")
    expect(p.locator(f"tr[data-doc='{no}']").first).to_contain_text("Mustand")


def test_checked_receipt_posts_what_arrived_and_shows_the_claim(page):
    p = page
    potato, milk, bag = seed(p.srv)
    open_inventory(p)
    fill_invoice(p, "R-1", potato, milk, bag)
    doc = p.locator("tr[data-doc='R-1']").first
    expect(doc).to_contain_text("kontrollitud 0/2")
    expect(doc.locator(".inv-post")).to_be_disabled()                  # nothing posts unchecked

    doc.locator(".inv-check").click()
    panel = p.locator("tr.inv-check-row[data-doc='R-1']")
    l1 = panel.locator(".chk-line[data-line='1']")
    l1.locator(".chk-short").click()
    l1.locator(".chk-qty").fill("3")                                    # 3 bags of 4
    l1.locator(".chk-save").click()
    panel = p.locator("tr.inv-check-row[data-doc='R-1']")
    expect(panel.locator(".chk-line[data-line='1'] .chk-state")).to_contain_text("puudu: saabus 75 kg, 300,00 €")
    expect(p.locator("tr[data-doc='R-1']").first.locator(".inv-post")).to_be_disabled()   # 1 of 2

    l2 = panel.locator(".chk-line[data-line='2']")
    l2.locator(".chk-damaged").click()
    l2.locator(".chk-qty").fill("8")
    l2.locator(".chk-save").click()                                     # damaged needs a note: refused
    expect(panel.locator(".chk-msg")).not_to_be_empty()
    expect(l2.locator(".chk-state")).to_contain_text("kontrollimata")
    l2.locator(".chk-note").fill("2 pakki katki")
    l2.locator(".chk-save").click()
    panel = p.locator("tr.inv-check-row[data-doc='R-1']")
    expect(panel.locator(".chk-line[data-line='2'] .chk-state")).to_contain_text("kahjustatud: saabus 8 l, 8,00 €")

    doc = p.locator("tr[data-doc='R-1']").first
    expect(doc).to_contain_text("kontrollitud 2/2")
    doc.locator(".inv-post").click()
    expect(p.locator("tr[data-doc='R-1']").first).to_contain_text("Kinnitatud")
    claim = p.locator("tr.inv-claim[data-doc='R-1']")
    expect(claim).to_contain_text("Kartul −25 kg (puudu)")
    expect(claim).to_contain_text("Piim −2 l (kahjustatud: 2 pakki katki)")
    expect(claim).to_contain_text("kokku −102,00 €")

    p.locator('[data-tab="stock"]').click()
    expect(p.locator("tr[data-item]:has(td:text-is('Kartul'))")).to_contain_text("75 kg")   # what arrived, not 100
    expect(p.locator("tr[data-item]:has(td:text-is('Piim'))")).to_contain_text("8 l")


def test_all_remaining_ok_and_plain_invoice_unchanged(page):
    p = page
    potato, milk, bag = seed(p.srv)
    open_inventory(p)
    fill_invoice(p, "R-2", potato, milk, bag)
    p.locator("tr[data-doc='R-2']").first.locator(".inv-check").click()
    p.locator("tr.inv-check-row[data-doc='R-2'] .chk-all-ok").click()
    doc = p.locator("tr[data-doc='R-2']").first
    expect(doc).to_contain_text("kontrollitud 2/2")
    expect(doc.locator(".inv-post")).to_be_enabled()
    doc.locator(".inv-post").click()
    expect(p.locator("tr[data-doc='R-2']").first).to_contain_text("Kinnitatud")
    expect(p.locator("tr.inv-claim[data-doc='R-2']")).to_have_count(0)  # all OK: nothing to claim

    fill_invoice(p, "R-3", potato, milk, bag, review=False)              # without the tick: as before
    doc = p.locator("tr[data-doc='R-3']").first
    expect(doc.locator(".inv-check")).to_have_count(0)
    expect(doc.locator(".inv-post")).to_be_enabled()
