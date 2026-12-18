"""PRODUCT CORE S1 in the browser: the supplier's wording is learned only when a person confirms it.

1) First invoice: "KARTUL PESTUD 25KG" is unknown; the receiver picks Kartul + Kott 25 kg, ticks
   "Jäta meelde", saves and posts.
2) Second invoice from the same supplier, other spelling ("Kartul, pestud 25 kg"): the line fills
   itself (item AND pack) and says it is a known name. No suggestion is clicked.
3) A typo ("kartlu pestud") is only SUGGESTED: nothing is filled until the receiver clicks it.
4) Milk 3,5% typed where only 2,5% exists: the suggestion carries a visible warning.
"""

from __future__ import annotations

import httpx
from playwright.sync_api import expect

from conftest import HEADERS
from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_item_packs_ui import new_invoice, save_and_post


def seed(srv):
    h = {**HEADERS, "X-Role": "manager"}
    potato = httpx.post(f"{srv.base}/api/v1/inventory/items", headers=h, json={
        "sku": "KARTUL", "name": "Kartul", "kind": "ingredient", "uom": "kg"}).json()["id"]
    httpx.post(f"{srv.base}/api/v1/inventory/items", headers=h, json={
        "sku": "PIIM25", "name": "Piim 2,5% 1 l", "kind": "ingredient", "uom": "l"})
    sup = httpx.post(f"{srv.base}/api/v1/inventory/suppliers", headers=h,
                     json={"code": "TALU", "name": "Talu OÜ"}).json()["id"]
    bag = httpx.post(f"{srv.base}/api/v1/inventory/items/{potato}/packs", headers=h, json={
        "name": "Kott 25 kg", "qty_micro": 25_000_000, "supplier_id": sup, "supplier_sku": "K25"}).json()["id"]
    return potato, bag


def test_supplier_wording_is_learned_only_when_confirmed(page):
    p = page
    potato, bag = seed(p.srv)
    open_inventory(p)

    # 1) unknown the first time: the person chooses and ticks
    new_invoice(p, "N-1")
    p.select_option("#inv-supplier", label="Talu OÜ")
    line = p.locator(".inv-line").first
    line.locator(".inv-sup-name").fill("KARTUL PESTUD 25KG")
    line.locator(".inv-sup-name").press("Tab")
    expect(line.locator(".inv-suggest")).to_contain_text("Kas see on")   # similar to Kartul: offered only
    expect(line.locator(".inv-item")).to_have_value("")
    line.locator(".inv-cand", has_text="Kott 25 kg").click()
    expect(line.locator(".inv-item")).to_have_value(str(potato))
    expect(line.locator(".inv-unit")).to_have_value(str(bag))
    expect(line.locator(".inv-remember input")).to_be_checked()          # a click = the person's choice, visible
    line.locator(".inv-qty").fill("2")
    line.locator(".inv-net").fill("80,00")
    save_and_post(p, "N-1")

    # 2) known the second time, in another spelling: filled, nothing to click
    new_invoice(p, "N-2")
    p.select_option("#inv-supplier", label="Talu OÜ")
    line = p.locator(".inv-line").first
    line.locator(".inv-sup-name").fill("Kartul, pestud 25 kg")
    line.locator(".inv-sup-name").press("Tab")
    expect(line.locator(".inv-suggest")).to_contain_text("tuntud nimetus")
    expect(line.locator(".inv-item")).to_have_value(str(potato))
    expect(line.locator(".inv-unit")).to_have_value(str(bag))
    expect(line.locator(".inv-remember input")).not_to_be_checked()     # nothing new to learn
    line.locator(".inv-qty").fill("1")
    line.locator(".inv-net").fill("40,00")
    save_and_post(p, "N-2")
    p.locator('[data-tab="stock"]').click()
    expect(p.locator("tr[data-item^='KARTUL']")).to_contain_text("75 kg")     # 2 + 1 bags x 25 kg

    # 3) a typo is a suggestion, never a fill
    new_invoice(p, "N-3")
    p.select_option("#inv-supplier", label="Talu OÜ")
    line = p.locator(".inv-line").first
    line.locator(".inv-sup-name").fill("kartlu pestud")
    line.locator(".inv-sup-name").press("Tab")
    expect(line.locator(".inv-cand").first).to_be_visible()
    expect(line.locator(".inv-item")).to_have_value("")

    # 4) similar is not identical (same line, new wording)
    line.locator(".inv-sup-name").fill("PIIM 3,5% 1L")
    line.locator(".inv-sup-name").press("Tab")
    expect(line.locator(".inv-differs")).to_contain_text("3.5% ≠ 2.5%")
    expect(line.locator(".inv-item")).to_have_value("")
