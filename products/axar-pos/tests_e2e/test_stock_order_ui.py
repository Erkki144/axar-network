"""Ordering: minimums are typed down the list, and what is below them is shown by supplier, ready to send."""

from __future__ import annotations

import os

from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_purchase_total_ui import line
from test_stock_forms_ui import add_goods, tab


def shot(p, name):
    if os.environ.get("AXAR_SHOTS"):
        for w in (1280, 390):
            p.set_viewport_size({"width": w, "height": 900})
            p.wait_for_timeout(200)
            assert p.evaluate("document.documentElement.scrollWidth <= innerWidth"), (name, w)
            p.screenshot(path=f"{os.environ['AXAR_SHOTS']}/{name}-{w}.png", full_page=True)
        p.set_viewport_size({"width": 1280, "height": 900})


def test_minimums_are_typed_and_the_order_is_ready_to_send(page):  # noqa: F811
    p = page
    open_inventory(p)
    add_goods(p, "Jahu", "Kartul", "Sool")
    tab(p, "invoices")
    p.click("#new-invoice")
    p.select_option("#inv-supplier", "new")
    p.fill("#inv-new-supplier", "Talu OÜ")
    p.fill("#inv-no", "T-1")
    line(p, 0, "Jahu (kg)", "10", "20,00", "2400")
    p.locator(".inv-line .inv-unit").select_option("new-pack")
    p.fill(".inv-line .inv-new-pack", "Kott 5 kg")
    p.fill(".inv-line .inv-new-pack-size", "5")
    p.fill(".inv-line .inv-qty", "2")
    p.click("#inv-save")
    p.get_by_role("button", name="Kinnita ja võta lattu").click()
    expect(p.locator("tr", has_text="T-1").first).to_contain_text("Kinnitatud")

    tab(p, "stock")
    expect(p.locator("#ord-open")).to_have_text("Tellimine", use_inner_text=True)
    p.click("#ord-open")
    expect(p.locator("#inv-body")).to_contain_text("Midagi pole vaja tellida")
    p.click("#ord-levels")
    p.fill("#lvl-find", "jah")
    low = p.get_by_label("Jahu: telli, kui alla (kg)")
    expect(p.get_by_label("Sool: telli, kui alla (kg)")).to_be_hidden()
    low.fill("12")
    low.press("Enter")
    target = p.get_by_label("Jahu: telli kuni (kg)")
    expect(target).to_be_focused()
    target.fill("11")
    target.press("Enter")                                              # the next goods are filtered out: the button
    expect(p.locator("#lvl-save")).to_be_focused()
    p.click("#lvl-save")
    expect(p.locator("#lvl-msg")).to_contain_text("ei saa olla väiksem")
    expect(target).to_be_focused()
    target.fill("21,5")
    p.click("#lvl-back")                                               # nothing typed is lost by leaving
    expect(p.locator("#lvl-msg")).to_contain_text("salvestamata muudatusi")
    p.fill("#lvl-find", "")
    p.get_by_label("Sool: telli, kui alla (kg)").fill("0,5")
    p.click("#lvl-save")
    expect(p.locator("#lvl-msg")).to_contain_text("Salvestatud (2).")
    expect(p.get_by_label("Jahu: telli kuni (kg)")).to_have_value("21,5")
    shot(p, "levels")
    p.click("#lvl-back")

    farm = p.locator(".ord-group", has_text="Talu OÜ")
    expect(farm.locator("tbody tr")).to_have_count(1)
    expect(farm.locator("tbody tr")).to_contain_text("3 × Kott 5 kg")  # 11,5 kg missing
    expect(farm.locator("tbody tr")).to_contain_text("= 15 kg")
    expect(farm).to_contain_text("Kokku umbes 30,00 €")
    salt = p.locator(".ord-group", has_text="tarnija teadmata")
    expect(salt).to_contain_text("hind teadmata")
    expect(salt).not_to_contain_text("Kokku")                          # no made-up 0,00
    p.set_viewport_size({"width": 390, "height": 844})                 # a phone hides no number and says what each one is
    for n in range(5):
        expect(farm.locator("tbody td").nth(n)).to_be_visible()
    p.set_viewport_size({"width": 1280, "height": 900})
    farm.locator("summary").click()
    text = farm.locator("textarea")
    expect(text).to_have_value("Tellimus · Kohviku ladu\nJahu: 3 × Kott 5 kg")
    farm.get_by_role("button", name="Kopeeri").click()
    expect(farm.locator("[role=status]")).to_contain_text("opeeri")
    shot(p, "order")
    p.click("#ord-back")
    expect(p.locator("#ord-open")).to_have_text("Tellimine (2)", use_inner_text=True)


def test_a_half_filled_list_waits_on_its_tab_and_two_people_never_overwrite_each_other(page):  # noqa: F811
    p = page
    open_inventory(p)
    add_goods(p, "Jahu")
    tab(p, "stock")
    p.click("#ord-open")
    p.click("#ord-levels")
    low = p.get_by_label("Jahu: telli, kui alla (kg)")
    low.fill("7")
    tab(p, "items")
    tab(p, "stock")
    expect(low).to_have_value("7")
    expect(p.locator("#inv-kept")).to_be_visible()
    p.set_viewport_size({"width": 390, "height": 844})
    expect(low).to_be_visible()
    expect(p.get_by_label("Jahu: telli kuni (kg)")).to_be_visible()
    p.set_viewport_size({"width": 1280, "height": 900})
    p.route("**/api/v1/inventory/levels", lambda r: r.fulfill(
        status=409, json={"detail": "somebody changed this meanwhile"}))
    p.click("#lvl-save")
    expect(p.locator("#lvl-msg")).to_contain_text("vahepeal")
    expect(low).to_have_value("7")
    p.unroute("**/api/v1/inventory/levels")
    low.fill("kolm")
    p.click("#lvl-save")
    expect(p.locator("#lvl-msg")).to_contain_text("Jahu: kogus on vigane")
    low.fill("7")
    p.click("#lvl-save")
    expect(p.locator("#lvl-msg")).to_contain_text("Salvestatud (1).")
    expect(p.locator("#inv-kept")).to_have_count(0)
