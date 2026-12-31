"""Correcting goods and suppliers, and finding an old purchase paper, in the office (roadmap row 9)."""

from __future__ import annotations

import os

from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_stock_forms_ui import add_goods, api, focused, invoice, tab


def shot(p, name):
    if os.environ.get("AXAR_SHOTS"):
        p.screenshot(path=f"{os.environ['AXAR_SHOTS']}/{name}.png", full_page=True)


def test_goods_are_corrected_where_they_are_listed(page):  # noqa: F811
    p = page
    open_inventory(p)
    add_goods(p, "Jahhu", "Sool")
    tab(p, "stock")
    expect(p.locator('[data-tab="items"]')).to_have_text("Kaubad")                 # all saved: nothing is left undone
    tab(p, "items")
    p.fill("#grp-new-name", "Kuivained")
    p.press("#grp-new-name", "Enter")
    expect(p.locator(".grp-node.active")).to_contain_text("Kuivained")
    p.click('.grp-node[data-group="all"]')
    p.click("tr[data-item='1001'] .item-edit-open")
    focused(p, "#item-edit-name")
    expect(p.locator("#item-edit-name")).to_have_value("Jahhu")
    expect(p.locator("#item-edit")).to_contain_text("Ühik kg jääb")
    p.fill("#item-edit-name", "sool")
    p.press("#item-edit-name", "Enter")                                          # Enter saves; the refusal is at its field
    expect(p.locator("#item-edit-err")).to_contain_text("Sellise nimega laokaup on juba olemas (kood 1002)")
    expect(p.locator("#item-edit-name")).to_have_attribute("aria-invalid", "true")
    p.fill("#item-edit-name", "Jahu")
    expect(p.locator("#item-edit-err")).to_have_text("")                          # being corrected: the old word goes
    p.fill("#item-edit-sku", "1002")
    p.press("#item-edit-sku", "Enter")
    expect(p.locator("#item-edit-err")).to_contain_text("Selle koodiga laokaup on juba olemas")
    expect(p.locator("#item-edit-sku")).to_have_attribute("aria-invalid", "true")
    shot(p, "kaup-viga")
    # not saved: it stays while the person looks at a group, at another tab, and presses another "Muuda"
    p.fill("#item-edit-sku", "J-1")
    p.click('.grp-node:has-text("Kuivained")')
    expect(p.locator(".grp-node.active")).to_contain_text("Kuivained")
    expect(p.locator("#item-edit-sku")).to_have_value("J-1")
    tab(p, "stock")
    tab(p, "items")
    expect(p.locator("#item-edit-sku")).to_have_value("J-1")
    p.click('.grp-node[data-group="all"]')
    p.click("tr[data-item='1002'] .item-edit-open")
    expect(p.locator("#grp-msg")).to_contain_text("Pooleli muudatus on salvestamata")
    expect(p.locator("#item-edit-name")).to_have_value("Jahu")
    p.select_option("#item-edit-group", label="Kuivained")
    p.click("#item-edit-save")
    expect(p.locator("#grp-msg")).to_contain_text("Salvestatud: Jahu, kood J-1, Kuivained")
    expect(p.locator("#item-edit")).to_have_count(0)
    expect(p.locator("tr[data-item='J-1'][data-group='Kuivained']")).to_be_visible()      # the group is the heading above its goods
    expect(p.locator(".list-group", has_text="Kuivained")).to_be_visible()
    expect(p.locator("tr[data-item='1002']")).to_contain_text("Sool")
    shot(p, "kaubad")
    # given up: nothing is written and the next one opens at once
    p.click("tr[data-item='J-1'] .item-edit-open")
    p.fill("#item-edit-name", "Midagi muud")
    p.click("#item-edit-cancel")
    p.click("tr[data-item='1002'] .item-edit-open")
    expect(p.locator("#item-edit-name")).to_have_value("Sool")
    assert sorted(x["name"] for x in api(p, "/api/v1/inventory/items")[1]) == ["Jahu", "Sool"]


def test_a_change_made_by_somebody_else_is_not_overwritten(page):  # noqa: F811
    p = page
    open_inventory(p)
    add_goods(p, "Jahu")
    p.click("tr[data-item='1001'] .item-edit-open")
    it = api(p, "/api/v1/inventory/items")[1][0]
    was = {k: it[k] for k in ("sku", "name", "kind", "group_id")}
    assert p.evaluate("""async ([id, body]) => (await fetch(`/api/v1/inventory/items/${id}`, { method: 'PUT',
      headers: { 'Content-Type': 'application/json', 'X-Tenant-ID': 'demo', 'X-Cashier-ID': 'kontor', 'X-Role': 'manager' },
      body: JSON.stringify(body) })).status""", [it["id"], {**was, "name": "Rukkijahu", "was": was}]) == 200
    p.fill("#item-edit-name", "Nisujahu")
    p.press("#item-edit-name", "Enter")
    expect(p.locator("#item-edit-err")).to_contain_text("Keegi muutis neid andmeid vahepeal")
    assert api(p, "/api/v1/inventory/items")[1][0]["name"] == "Rukkijahu"


def test_a_supplier_is_corrected_and_an_old_paper_is_found(page):  # noqa: F811
    p = page
    open_inventory(p)
    add_goods(p, "Jahu", "Õli")
    invoice(p, "A-1", "Jahu")
    invoice(p, "B-2", "Õli")
    assert api(p, "/api/v1/inventory/suppliers", {"code": "MEIEREI", "name": "Meierei"})[0] == 201
    p.click("#inv-suppliers")
    p.fill("#sup-q", "talu")
    expect(p.locator(".sup-list tbody tr:visible")).to_have_count(1)
    p.click(".sup-list tbody tr:visible .sup-edit-open")
    focused(p, "#sup-edit-name")
    p.fill("#sup-edit-name", "meierei")
    p.press("#sup-edit-name", "Enter")
    expect(p.locator("#sup-edit-err")).to_contain_text("Sellise nimega tarnija on juba olemas")
    p.fill("#sup-edit-name", "Talu ja Pojad OÜ")
    p.click("#sup-back")
    expect(p.locator("#sup-msg")).to_contain_text("Pooleli muudatus on salvestamata")
    p.fill("#sup-q", "")
    p.click(".sup-list tr[data-supplier='MEIEREI'] .sup-edit-open")               # nor does opening another one drop it
    expect(p.locator("#sup-edit-name")).to_have_value("Talu ja Pojad OÜ")
    shot(p, "tarnija")
    p.press("#sup-edit-name", "Enter")
    expect(p.locator("#sup-msg")).to_contain_text("Salvestatud: Talu ja Pojad OÜ")
    p.click("#sup-back")
    expect(p.locator("tr[data-doc='A-1']")).to_contain_text("Talu ja Pojad OÜ")

    p.fill("#inv-find-q", "õli")
    p.press("#inv-find-q", "Enter")
    expect(p.locator("tr[data-doc]")).to_have_count(1)
    expect(p.locator("tr[data-doc='B-2']")).to_be_visible()
    shot(p, "otsing")
    p.fill("#inv-find-from", "2026-01-01")
    tab(p, "stock")                                                               # looking for something is not work left undone
    expect(p.locator('[data-tab="invoices"]')).to_have_text("Ostuarved")
    tab(p, "invoices")
    expect(p.locator("#inv-find-q")).to_have_value("õli")
    expect(p.locator("tr[data-doc]")).to_have_count(1)
    p.fill("#inv-find-q", "pole olemas")
    p.click("#inv-find-go")
    expect(p.locator("#inv-body")).to_contain_text("Selliseid dokumente ei leitud.")
    p.click("#inv-find-clear")
    expect(p.locator("tr[data-doc]")).to_have_count(2)
    p.fill("#inv-find-from", "2026-02-02")
    p.fill("#inv-find-to", "2026-02-01")
    p.click("#inv-find-go")
    expect(p.locator("#inv-find-msg")).to_contain_text("Alguskuupäev on lõpust hilisem.")
    # a new supplier with the name the old one had: its code is still taken, the person need not know
    p.click("#new-invoice")
    p.select_option("#inv-supplier", "new")
    p.fill("#inv-new-supplier", "Talu OÜ")
    p.fill("#inv-no", "C-3")
    p.locator(".inv-item").first.select_option(label="Jahu (kg)")
    p.locator(".inv-qty").first.fill("1")
    p.locator(".inv-net").first.fill("1,00")
    p.click("#inv-save")
    expect(p.locator("tr[data-doc='C-3']")).to_contain_text("Talu OÜ")
    expect(p.locator("tr[data-doc]")).to_have_count(3)


def test_a_slow_list_does_not_land_on_a_new_invoice(page):  # noqa: F811
    p = page
    open_inventory(p)
    add_goods(p, "Jahu")
    invoice(p, "A-1", "Jahu")
    held = []
    p.route("**/api/v1/inventory/documents?q=A", lambda r: held.append(r))
    p.fill("#inv-find-q", "A")
    p.press("#inv-find-q", "Enter")
    p.click("#new-invoice")
    p.fill("#inv-no", "D-4")
    while not held:
        p.wait_for_timeout(20)
    with p.expect_response("**/api/v1/inventory/documents?q=A"):
        held[0].continue_()
    p.wait_for_timeout(200)
    expect(p.locator("tr[data-doc]")).to_have_count(0)
    expect(p.locator("#inv-no")).to_have_value("D-4")


def test_goods_go_out_of_use_and_come_back_from_their_own_list(page):  # noqa: F811
    p = page
    open_inventory(p)
    add_goods(p, "Jahu", "Vana jahu")
    p.fill("#item-new-name", "Poolik")
    p.click("tr[data-item='1002'] .item-edit-open")
    p.fill("#item-edit-name", "Vana jahu 2")
    p.click("#item-edit-out")
    expect(p.locator("#item-edit-err")).to_contain_text("Salvesta enne muudatus")
    p.click("#item-edit-cancel")
    p.click("tr[data-item='1002'] .item-edit-open")
    p.dblclick("#item-edit-out")
    expect(p.locator("#grp-msg")).to_contain_text("Kasutusest väljas: Vana jahu")
    expect(p.locator("tr[data-item='1002']")).to_have_count(0)
    expect(p.locator("tr[data-item='1001']")).to_have_count(1)
    tab(p, "production")
    p.select_option("#prod-item", label="Jahu (kg)")
    expect(p.locator("#prod-lines .inv-item").first).not_to_contain_text("Vana jahu")                # nobody is offered it
    expect(p.locator("#prod-item")).not_to_contain_text("Vana jahu")
    tab(p, "items")
    expect(p.locator("#item-new-name")).to_have_value("Poolik")
    p.click('.grp-node[data-group="off"]')
    expect(p.locator("tr[data-item='1002']")).to_contain_text("Vana jahu")
    expect(p.locator("#item-new-name")).to_be_hidden()
    expect(p.locator(".grp-node.active")).to_have_css("color", "rgb(255, 255, 255)")                # readable on the dark ground
    expect(p.locator(".item-pick")).to_have_count(0)
    shot(p, "kasutusest-valjas")
    p.click("tr[data-item='1002'] .item-back")
    expect(p.locator("#grp-msg")).to_contain_text("Kasutusel: Vana jahu, rühmata.")
    expect(p.locator(".grp-items")).to_contain_text("Kõik kaubad on kasutusel")
    p.click('.grp-node[data-group="all"]')
    expect(p.locator("tr[data-item='1002']")).to_have_count(1)
    expect(p.locator("#item-new-name")).to_have_value("Poolik")
    p.click("tr[data-item='1002'] .item-edit-open")
    shot(p, "kaup-muuda")
