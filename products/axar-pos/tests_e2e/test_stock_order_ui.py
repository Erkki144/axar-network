"""Ordering: minimums are typed down the list, and what is below them is shown by supplier, ready to send."""

from __future__ import annotations

import os

from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_phone_tables_ui import KG, send
from test_purchase_total_ui import line
from test_stock_forms_ui import add_goods, api, tab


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

    farm = p.locator(".ord-group", has=p.locator("h3", has_text="Talu OÜ"))
    expect(farm.locator("tbody tr")).to_have_count(1)
    expect(farm.locator("tbody tr")).to_contain_text("× Kott 5 kg")
    expect(p.get_by_label("Jahu: telli (Kott 5 kg)")).to_have_value("3")  # 11,5 kg missing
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


def test_an_order_is_sent_comes_in_two_parts_and_is_not_asked_for_again(page):  # noqa: F811
    p = page
    open_inventory(p)
    add_goods(p, "Jahu", "Kartul")
    ids = {x["name"]: x["id"] for x in api(p, "/api/v1/inventory/items")[1]}
    wh = api(p, "/api/v1/inventory/warehouses")[1][0]["id"]
    sup = send(p, "suppliers", {"code": "TALU", "name": "Talu OÜ"})["id"]
    bag = send(p, f"items/{ids['Jahu']}/packs", {"name": "Kott 5 kg", "qty_micro": 5 * KG})["id"]
    d = send(p, "documents", {"supplier_id": sup, "doc_type": "invoice", "doc_no": "T-1", "doc_date": "2026-12-20", "warehouse_id": wh, "lines": [
        {"item_id": ids["Jahu"], "pack_id": bag, "pack_count": 1, "net_cents": 1000, "vat_rate_bp": 2400},
        {"item_id": ids["Kartul"], "qty_micro": KG, "net_cents": 100, "vat_rate_bp": 2400}]})
    send(p, f"documents/{d['id']}/post", {}, 200)
    level = {"was_min": None, "was_target": None}
    assert p.evaluate("""async ([body]) => (await fetch('/api/v1/inventory/levels', { method: 'PUT', headers: { 'Content-Type': 'application/json',
      'X-Tenant-ID': 'demo', 'X-Cashier-ID': 'kontor', 'X-Role': 'manager' }, body: JSON.stringify(body) })).status""", [{"warehouse_id": wh, "lines": [
        {"item_id": ids["Jahu"], "min_qty_micro": 10 * KG, "target_qty_micro": 20 * KG, **level},
        {"item_id": ids["Kartul"], "min_qty_micro": 5 * KG, "target_qty_micro": None, **level}]}]) == 200

    tab(p, "stock")
    p.click("#ord-open")
    flour, potato = p.get_by_label("Jahu: telli (Kott 5 kg)"), p.get_by_label("Kartul: telli (kg)")
    expect(flour).to_have_value("3")
    expect(potato).to_have_value("4")
    flour.fill("kolm")                                                 # not understood is never "nothing"
    p.click("[data-act=ordered]")
    expect(p.locator(".ord-group")).to_contain_text("Jahu: kogus on vigane")
    expect(flour).to_be_focused()
    flour.fill("4")
    expect(p.locator(".ord-group")).to_contain_text("Kokku umbes 44,00 €")
    expect(p.locator(".ord-text textarea")).to_have_value("Tellimus · Kohviku ladu\nJahu: 4 × Kott 5 kg\nKartul: 4 kg")
    tab(p, "items")                                                    # a look elsewhere loses nothing
    tab(p, "stock")
    p.click("#ord-open")
    expect(flour).to_have_value("4")
    shot(p, "order-advice")
    p.click("[data-act=ordered]")
    expect(p.locator("#ord-msg")).to_contain_text("Märgitud tellituks: Talu OÜ")
    expect(p.locator("#inv-body")).to_contain_text("Midagi pole vaja tellida")
    sent = p.locator(".ord-sent")
    expect(sent.locator("tbody tr").first).to_contain_text("4 × Kott 5 kg")
    shot(p, "order-sent")

    # Half of it comes: number, one quantity, prices. The potatoes did not come.
    p.click("[data-act=invoice]")
    expect(p.locator("[data-tab=invoices]")).to_have_attribute("aria-selected", "true")
    expect(p.locator("#inv-no")).to_be_focused()
    assert (p.locator("#inv-supplier").input_value(), p.locator("#inv-supplier").is_disabled()) == (str(sup), True)
    rows = p.locator(".inv-line")
    assert [(r.locator(".inv-qty").input_value(), r.locator(".inv-net").input_value()) for r in rows.all()] == [("4", ""), ("4", "")]
    expect(rows.nth(0).locator(".inv-nonrec input")).not_to_be_checked()
    shot(p, "order-came")
    p.fill("#inv-no", "T-2")
    rows.nth(0).locator(".inv-qty").fill("2")
    rows.nth(0).locator(".inv-net").fill("20,00")
    rows.nth(1).get_by_label("Eemalda rida").click()
    p.click("#inv-save")
    expect(p.locator("tr", has_text="T-2").first).to_contain_text("Mustand")
    tab(p, "stock")
    p.click("#ord-open")
    expect(sent).to_contain_text("Kinnitamata dokument: T-2")
    tab(p, "invoices")
    p.get_by_role("button", name="Kinnita ja võta lattu").click()
    expect(p.locator("tr", has_text="T-2").first).to_contain_text("Kinnitatud")
    tab(p, "stock")
    p.click("#ord-open")
    expect(sent.locator("td[data-label=Tulemata]")).to_have_text(["10 kg", "4 kg"])
    p.click("[data-act=note]")                                         # the second part has only what is missing
    expect(rows).to_have_count(2)
    assert [r.locator(".inv-qty").input_value() for r in rows.all()] == ["2", "4"]
    p.get_by_role("button", name="Loobu").click()

    tab(p, "stock")
    p.click("#ord-open")
    p.click("[data-act=close]")                                        # the rest does not come: it is advised again
    expect(p.locator("#inv-body")).to_contain_text("Vaja tellida")
    expect(potato).to_have_value("4")
    p.click("#ord-done > summary")
    p.click("[data-act=reopen]")
    expect(p.locator("[data-act=close]")).to_have_text("Rohkem ei tule")
    expect(potato).to_have_count(0)

    # An invoice half typed on its own tab is not thrown away by goods that came.
    tab(p, "invoices")
    p.click("#new-invoice")
    p.fill("#inv-no", "POOLELI")
    tab(p, "stock")
    p.click("#ord-open")
    p.click("[data-act=invoice]")
    expect(sent).to_contain_text("on pooleli dokument")
    tab(p, "invoices")
    expect(p.locator("#inv-no")).to_have_value("POOLELI")


def test_goods_above_their_minimum_are_added_and_an_order_starts_from_nothing(page):  # noqa: F811
    p = page
    open_inventory(p)
    add_goods(p, "Jahu", "Kartul", "Sool")
    ids = {x["name"]: x["id"] for x in api(p, "/api/v1/inventory/items")[1]}
    wh = api(p, "/api/v1/inventory/warehouses")[1][0]["id"]
    talu = send(p, "suppliers", {"code": "TALU", "name": "Talu OÜ"})["id"]
    meri = send(p, "suppliers", {"code": "MERI", "name": "Meri OÜ"})["id"]
    bag = send(p, f"items/{ids['Jahu']}/packs", {"name": "Kott 5 kg", "qty_micro": 5 * KG, "supplier_id": talu, "supplier_sku": "J-5"})["id"]
    d = send(p, "documents", {"supplier_id": talu, "doc_type": "invoice", "doc_no": "T-1", "doc_date": "2026-12-20", "warehouse_id": wh, "lines": [
        {"item_id": ids["Jahu"], "pack_id": bag, "pack_count": 1, "net_cents": 1000, "vat_rate_bp": 2400}]})
    send(p, f"documents/{d['id']}/post", {}, 200)
    tab(p, "stock")
    p.click("#ord-open")
    expect(p.locator("#inv-body")).to_contain_text("Midagi pole vaja tellida")
    expect(p.locator("#ord-new-warehouse")).to_have_count(0)           # one warehouse: nothing to choose
    p.select_option("#ord-new-supplier", label="Talu OÜ")
    farm = p.locator(f"[data-order='{wh}/{talu}']")
    add = farm.locator(".ord-add")
    expect(add).to_be_focused()
    assert add.evaluate("(s) => [...s.querySelectorAll('optgroup')].map((g) => [g.label, [...g.children].map((o) => o.text)])") == [
        ["Sellelt tarnijalt ostetud", ["Jahu"]], ["Muud kaubad", ["Kartul", "Sool"]]]
    farm.locator("[data-act=ordered]").click()
    expect(farm).to_contain_text("Lisa vähemalt üks kaup")
    add.select_option(label="Jahu")
    flour = p.get_by_label("Jahu: telli (Kott 5 kg)")
    expect(flour).to_be_focused()
    expect(flour).to_have_value("")
    flour.fill("2")
    expect(farm).to_contain_text("Kokku umbes 20,00 €")
    add.select_option(label="Sool")
    p.get_by_label("Sool: telli (kg)").fill("1,5")
    add.select_option(label="Kartul")
    farm.get_by_role("button", name="Kartul: võta tellimusest ära").click()
    expect(p.get_by_label("Kartul: telli (kg)")).to_have_count(0)
    expect(flour).to_have_value("2")                                   # taking one away keeps the rest
    tab(p, "items")
    tab(p, "stock")
    p.click("#ord-open")
    expect(p.get_by_label("Sool: telli (kg)")).to_have_value("1,5")    # and so does a look elsewhere
    shot(p, "order-any")
    farm.locator("[data-act=ordered]").click()
    sent = p.locator(".ord-sent")
    expect(sent.locator("td[data-label=Tellitud]")).to_have_text(["2 × Kott 5 kg= 10 kg", "1,5 kg"])
    expect(farm).to_have_count(0)

    # The same goods from somebody else: not in the first supplier's bag and not for the first supplier's price.
    p.select_option("#ord-new-supplier", label="Meri OÜ")
    sea = p.locator(f"[data-order='{wh}/{meri}']")
    sea.locator(".ord-add").select_option(label="Jahu")
    p.get_by_label("Jahu: telli (kg)").fill("4")
    expect(sea).to_contain_text("hind teadmata")
    expect(sea).to_contain_text("Teel juba 10 kg")
    sea.locator("[data-act=ordered]").click()
    expect(sent).to_have_count(2)
    p.select_option("#ord-new-supplier", label="Meri OÜ")
    sea.locator("[data-act=drop]").click()
    expect(sea).to_have_count(0)


def test_an_order_goes_to_the_chosen_warehouse_and_the_other_keeps_its_own(page):  # noqa: F811
    p = page
    open_inventory(p)
    add_goods(p, "Jahu")
    item = api(p, "/api/v1/inventory/items")[1][0]["id"]
    first = api(p, "/api/v1/inventory/warehouses")[1][0]
    second = send(p, "warehouses", {"location_id": first["location_id"], "code": "KELDER", "name": "Kelder"})["id"]
    sup = send(p, "suppliers", {"code": "TALU", "name": "Talu OÜ"})["id"]
    d = send(p, "documents", {"supplier_id": sup, "doc_type": "invoice", "doc_no": "T-1", "doc_date": "2026-12-20", "warehouse_id": second,
                              "lines": [{"item_id": item, "qty_micro": 7 * KG, "net_cents": 700, "vat_rate_bp": 2400}]})
    send(p, f"documents/{d['id']}/post", {}, 200)
    tab(p, "items")
    tab(p, "stock")                                                    # the lists are read anew
    p.reload()
    open_inventory(p)
    tab(p, "stock")
    p.click("#ord-open")
    expect(p.locator("#ord-new-warehouse")).to_have_value(str(first["id"]))
    for wh, stock, qty in ((first["id"], "0 kg", "2"), (second, "7 kg", "3")):
        p.select_option("#ord-new-warehouse", str(wh))
        p.select_option("#ord-new-supplier", label="Talu OÜ")
        box = p.locator(f"[data-order='{wh}/{sup}']")
        box.locator(".ord-add").select_option(label="Jahu")
        expect(box.locator("td[data-label=Laos]")).to_have_text(stock)
        box.locator(".ord-qty").fill(qty)
    box.locator("[data-act=ordered]").click()                          # the second; the first is still being written
    expect(p.locator(".ord-sent")).to_have_count(1)
    expect(p.locator(".ord-sent h3")).to_have_text("Talu OÜ · Kelder")
    expect(p.locator(f"[data-order='{first['id']}/{sup}'] .ord-qty")).to_have_value("2")
    expect(p.locator(f"[data-order='{first['id']}/{sup}']")).not_to_contain_text("Teel juba")
    assert [(o["warehouse_id"], o["lines"][0]["qty_micro"]) for o in api(p, "/api/v1/inventory/orders")[1]] == [(second, 3 * KG)]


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


def test_goods_on_their_way_stay_in_use_and_unasked_goods_are_said(page):  # noqa: F811
    """F120, F121: ordered salt cannot be put out of use before it came; flour nobody ordered, on the paper of that
    order, is said where flour is advised."""
    p = page
    open_inventory(p)
    add_goods(p, "Jahu", "Sool")
    ids = {x["name"]: x["id"] for x in api(p, "/api/v1/inventory/items")[1]}
    wh = api(p, "/api/v1/inventory/warehouses")[1][0]["id"]
    talu = send(p, "suppliers", {"code": "TALU", "name": "Talu OÜ"})["id"]
    level = {"warehouse_id": wh, "lines": [{"item_id": ids["Jahu"], "min_qty_micro": 10 * KG, "target_qty_micro": None, "was_min": None, "was_target": None}]}
    assert p.evaluate("""async (body) => (await fetch('/api/v1/inventory/levels', { method: 'PUT', body: JSON.stringify(body),
      headers: { 'Content-Type': 'application/json', 'X-Tenant-ID': 'demo', 'X-Cashier-ID': 'kontor', 'X-Role': 'manager' } })).status""", level) == 200
    o = send(p, "orders", {"supplier_id": talu, "warehouse_id": wh, "lines": [{"item_id": ids["Sool"], "qty_micro": 2 * KG, "was_on_way_micro": 0}]})
    send(p, "documents", {"supplier_id": talu, "doc_type": "delivery_note", "doc_no": "SL-7", "doc_date": "2026-12-20", "warehouse_id": wh, "order_id": o["id"],
                          "lines": [{"item_id": ids["Jahu"], "qty_micro": 3 * KG, "net_cents": 300, "vat_rate_bp": 2400}]})

    tab(p, "items")
    p.get_by_role("button", name="Muuda: Sool", exact=True).click()
    p.click("#item-edit-out")
    expect(p.locator("#item-edit-err")).to_contain_text("Kaup on tellitud ja teel (tarnija Talu OÜ)")
    shot(p, "item-on-way")
    p.click("#item-edit-cancel")

    tab(p, "stock")
    p.click("#ord-open")
    expect(p.locator("tr[data-item]", has_text="Jahu")).to_contain_text("Kinnitamata ostudokumendil juba 3 kg")
    p.locator(".ord-sent [data-act=close]").click()                    # the words of the refusal lead here
    expect(p.locator(".ord-sent")).to_contain_text("Lõpetatud")
    tab(p, "items")
    p.get_by_role("button", name="Muuda: Sool", exact=True).click()
    p.click("#item-edit-out")
    expect(p.locator("#inv-body")).to_contain_text("Kasutusest väljas: Sool")

    tab(p, "stock")
    p.click("#ord-open")
    p.click("#ord-done > summary")
    p.locator(".ord-sent [data-act=reopen]").click()                   # salt cannot be awaited while it is out of use
    expect(p.locator(".ord-sent")).to_contain_text("Kaup „Sool“ ei ole kasutusel")
    assert api(p, "/api/v1/inventory/orders")[1][0]["state"] == "closed"


def test_a_live_update_does_not_lose_the_way_to_the_new_order(page):  # noqa: F811
    """F123: stock changed while the list was being read for a chosen supplier: the update drew the page, and the
    person was not taken to the goods."""
    p = page
    open_inventory(p)
    add_goods(p, "Jahu")
    item = api(p, "/api/v1/inventory/items")[1][0]["id"]
    wh = api(p, "/api/v1/inventory/warehouses")[1][0]["id"]
    talu = send(p, "suppliers", {"code": "TALU", "name": "Talu OÜ"})["id"]
    d = send(p, "documents", {"supplier_id": talu, "doc_type": "invoice", "doc_no": "T-1", "doc_date": "2026-12-20", "warehouse_id": wh, "lines": [
        {"item_id": item, "qty_micro": KG, "net_cents": 100, "vat_rate_bp": 2400}]})
    tab(p, "stock")
    p.click("#ord-open")
    expect(p.locator("#ord-new-supplier")).to_be_visible()
    held = []
    p.route("**/api/v1/inventory/to-order", lambda r: held.append(r) if len(held) < 2 else r.continue_())
    p.select_option("#ord-new-supplier", label="Talu OÜ")
    p.evaluate("document.activeElement.blur()")                        # a phone's chooser takes the focus away
    send(p, f"documents/{d['id']}/post", {}, 200)
    for _ in range(100):                                               # the live update reads the list as well
        if len(held) == 2:
            break
        p.wait_for_timeout(100)
    assert len(held) == 2
    with p.expect_response("**/api/v1/inventory/orderable*") as own:   # the choice has its answer first ...
        held[0].continue_()
    own.value.finished()
    p.wait_for_timeout(300)
    expect(p.locator(f"[data-order='{wh}/{talu}']")).to_have_count(0)
    held[1].continue_()                                                # ... and the update draws the page
    expect(p.locator(f"[data-order='{wh}/{talu}'] .ord-add")).to_be_focused()
