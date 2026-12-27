"""PRODUCT CORE S1 in the browser: the supplier's wording is learned only when a person confirms it.

1) First invoice: "KARTUL PESTUD 25KG" is unknown; the receiver picks Kartul + Kott 25 kg, ticks
   "Jäta meelde", saves and posts.
2) Second invoice from the same supplier, other spelling ("Kartul, pestud 25 kg"): the line fills
   itself (item AND pack) and says it is a known name. No suggestion is clicked.
3) A typo ("kartlu pestud") is only SUGGESTED: nothing is filled until the receiver clicks it.
4) Milk 3,5% typed where only 2,5% exists: the suggestion carries a visible warning.
5) AION #197: a slow answer that arrives after the wording or the supplier changed must not
   touch the line, and any change withdraws the "remember" tick.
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
    expect(line.locator(".inv-remember input")).not_to_be_checked()      # a choice is not consent to learn (AION #197)
    line.locator(".inv-remember input").check()                          # the person ticks it, on purpose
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
    expect(p.locator("tr[data-item]:has(td:text-is('Kartul'))")).to_contain_text("75 kg")     # 2 + 1 bags x 25 kg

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


def _held_match(p):
    """Hold every match answer until the test releases it, as on a slow network."""
    held = []
    p.route("**/api/v1/inventory/receiving/match", lambda route: held.append(route))
    def release():
        for route in held:
            route.fulfill(response=route.fetch())   # the real (now stale) answer arrives
        held.clear()
    return held, release


def test_stale_match_answer_does_not_change_the_line(page):
    p = page
    seed(p.srv)
    h = {**HEADERS, "X-Role": "manager"}
    httpx.post(f"{p.srv.base}/api/v1/inventory/suppliers", headers=h, json={"code": "MUU", "name": "Muu OÜ"})
    open_inventory(p)
    # teach the name once over the API path the UI uses (a confirmed, known name)
    new_invoice(p, "S-1")
    p.select_option("#inv-supplier", label="Talu OÜ")
    line = p.locator(".inv-line").first
    line.locator(".inv-sup-name").fill("KARTUL PESTUD 25KG")
    line.locator(".inv-sup-name").press("Tab")
    line.locator(".inv-cand", has_text="Kott 25 kg").click()
    line.locator(".inv-remember input").check()
    line.locator(".inv-qty").fill("1")
    line.locator(".inv-net").fill("40,00")
    save_and_post(p, "S-1")

    for change in ("clear_name", "other_supplier"):
        held, release = _held_match(p)
        if change != "clear_name":                                      # the unsaved invoice of the round before waits
            p.locator('[data-tab="invoices"]').click()
            p.click("#inv-start-over")
        new_invoice(p, f"S-{change}")
        p.select_option("#inv-supplier", label="Talu OÜ")
        line = p.locator(".inv-line").first
        line.locator(".inv-sup-name").fill("Kartul pestud 25 kg")       # known: the answer WOULD fill the line
        line.locator(".inv-sup-name").press("Tab")
        line.locator(".inv-remember input").check()
        if change == "clear_name":
            line.locator(".inv-sup-name").fill("")
            line.locator(".inv-sup-name").press("Tab")
        else:
            p.select_option("#inv-supplier", label="Muu OÜ")
        expect(line.locator(".inv-remember input")).not_to_be_checked()  # consent withdrawn with the context
        for _ in range(40):
            if held: break
            p.wait_for_timeout(100)
        assert held, "the match request was not sent"
        release()                                                        # the old answer arrives now
        p.wait_for_timeout(800)
        expect(line.locator(".inv-item")).to_have_value("")              # ... and changes nothing
        expect(line.locator(".inv-suggest")).not_to_contain_text("tuntud")
        p.unroute("**/api/v1/inventory/receiving/match")


def test_changing_unit_or_item_withdraws_remember_and_save_waits_for_match(page):
    p = page
    potato, bag = seed(p.srv)
    open_inventory(p)
    new_invoice(p, "W-1")
    p.select_option("#inv-supplier", label="Talu OÜ")
    line = p.locator(".inv-line").first
    line.locator(".inv-sup-name").fill("KARTUL PESTUD 25KG")
    line.locator(".inv-sup-name").press("Tab")
    line.locator(".inv-cand", has_text="Kott 25 kg").click()
    expect(line.locator(".inv-unit")).to_have_value(str(bag))
    line.locator(".inv-remember input").check()
    line.locator(".inv-unit").select_option("base")                      # another unit: consent withdrawn
    expect(line.locator(".inv-remember input")).not_to_be_checked()
    line.locator(".inv-remember input").check()
    line.locator(".inv-item").select_option(str(potato))                 # item re-chosen: withdrawn again
    expect(line.locator(".inv-remember input")).not_to_be_checked()

    # a save while a match is still on its way waits for it
    posts = []
    p.on("request", lambda r: posts.append(r.url) if r.method == "POST" and r.url.endswith("/inventory/documents") else None)
    held, release = _held_match(p)
    line.locator(".inv-qty").fill("10")
    line.locator(".inv-net").fill("8,00")
    line.locator(".inv-sup-name").fill("Kartul pestud")
    p.click("#inv-save")                                                 # blur -> match sent, then save
    for _ in range(40):
        if held: break
        p.wait_for_timeout(100)
    assert held, "the match request was not sent"
    p.wait_for_timeout(500)
    assert posts == [], "the document was saved before the match answer arrived"
    release()
    expect(p.locator("tr[data-doc='W-1']")).to_contain_text("Mustand")
    assert len(posts) == 1
    p.unroute("**/api/v1/inventory/receiving/match")
