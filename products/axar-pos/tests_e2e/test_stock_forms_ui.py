"""Filling the stock forms (owner 25.12): Enter goes on, a mistake is shown at its field in Estonian, the last
choices stay, and nothing typed is lost when the person looks at another tab."""

from __future__ import annotations

from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)



def api(p, path, body=None):
    return p.evaluate("""async ([path, body]) => { const r = await fetch(path, { method: body ? 'POST' : 'GET',
      headers: { 'Content-Type': 'application/json', 'X-Tenant-ID': 'demo', 'X-Cashier-ID': 'kontor', 'X-Role': 'manager' },
      body: body ? JSON.stringify(body) : undefined }); return [r.status, await r.json()]; }""", [path, body])


def tab(p, name):
    p.click(f'[data-tab="{name}"]')


def add_goods(p, *names, uom="kg"):
    tab(p, "items")
    for n in names:
        p.select_option("#item-new-uom", uom)
        p.fill("#item-new-name", n)
        p.press("#item-new-name", "Enter")
        expect(p.locator("#grp-msg")).to_contain_text(f"Lisatud: {n}")


def focused(p, selector):
    p.wait_for_function("s => document.activeElement?.matches(s)", arg=selector)


def invoice(p, no, name, qty="10", net="20,00"):
    tab(p, "invoices")
    p.click("#new-invoice")
    if p.locator("#inv-supplier option").count() > 2:
        p.select_option("#inv-supplier", label="Talu OÜ")
    else:
        p.select_option("#inv-supplier", "new")
        p.fill("#inv-new-supplier", "Talu OÜ")
    p.fill("#inv-no", no)
    p.locator(".inv-item").first.select_option(label=f"{name} (kg)")
    p.locator(".inv-qty").first.fill(qty)
    p.locator(".inv-net").first.fill(net)
    p.click("#inv-save")
    p.click(f"tr[data-doc='{no}'] .inv-post")
    expect(p.locator(f"tr[data-doc='{no}']")).to_contain_text("Kinnitatud")


def test_goods_are_added_one_after_another_with_enter(page):  # noqa: F811
    p = page
    open_inventory(p)
    add_goods(p, "Jahu", "Suhkur")
    focused(p, "#item-new-name")
    expect(p.locator("#grp-msg")).to_contain_text("kood 1002")
    p.fill("#item-new-name", "suhkur")
    p.press("#item-new-name", "Enter")
    expect(p.locator("#grp-msg")).to_contain_text("Sellise nimega laokaup on juba olemas (kood 1002)")
    expect(p.locator("#item-new-name")).to_have_attribute("aria-invalid", "true")
    # the name typed first, the right group chosen after
    p.fill("#item-new-name", "Piim")
    p.select_option("#item-new-uom", "l")
    p.fill("#grp-new-name", "Piimatooted")
    p.press("#grp-new-name", "Enter")
    expect(p.locator(".grp-node.active")).to_contain_text("Piimatooted")
    expect(p.locator("#item-new-name")).to_have_value("Piim")
    expect(p.locator("#item-new-uom")).to_have_value("l")
    expect(p.locator("#grp-new-name")).to_have_value("")


def test_a_half_written_invoice_waits_and_learns_the_goods_added_meanwhile(page):  # noqa: F811
    p = page
    open_inventory(p)
    add_goods(p, "Jahu")
    tab(p, "invoices")
    p.click("#new-invoice")
    p.select_option("#inv-supplier", "new")
    p.fill("#inv-new-supplier", "Talu OÜ")
    p.fill("#inv-no", "A-1")
    p.press("#inv-no", "Enter")
    focused(p, "#inv-date")                                                       # Enter goes on, it saves nothing
    line = p.locator(".inv-line")
    line.first.locator(".inv-item").select_option(label="Jahu (kg)")
    line.first.locator(".inv-qty").fill("10")
    line.first.locator(".inv-qty").press("Enter")
    focused(p, ".inv-net")
    line.first.locator(".inv-net").fill("20,00")
    line.first.locator(".inv-net").press("Enter")
    expect(line).to_have_count(2)
    focused(p, ".inv-line:nth-child(2) .inv-sup-name")
    add_goods(p, "Sool")                                                          # it was missing: added in between
    expect(p.locator('[data-tab="invoices"]')).to_have_text("Ostuarved · pooleli")
    p.click("#office-tab-today")
    p.click('[data-tab="invoices"]')
    tab(p, "invoices")
    expect(p.locator("#inv-kept")).to_contain_text("pooleli töö on alles")
    expect(p.locator("#inv-no")).to_have_value("A-1")
    expect(line).to_have_count(2)
    line.nth(1).locator(".inv-item").select_option(label="Sool (kg)")
    p.click("#inv-save")
    expect(p.locator(".dialog-error")).to_contain_text("Kogus on vigane")
    focused(p, ".inv-line:nth-child(2) .inv-qty")
    assert api(p, "/api/v1/inventory/suppliers")[1] == []                          # a mistake leaves nothing half made
    line.nth(1).locator(".inv-qty").fill("5")
    p.click("#office-tab-today")                                                       # straight from the half-written page
    p.click('[data-tab="invoices"]')
    expect(line.nth(1).locator(".inv-qty")).to_have_value("5")
    line.nth(1).locator(".inv-net").fill("3,00")
    line.nth(1).locator(".inv-net").press("Enter")
    expect(line).to_have_count(3)
    p.click("#inv-save")                                                          # the empty third line is no mistake
    expect(p.locator("tr[data-doc='A-1']")).to_contain_text("Mustand")
    tab(p, "stock")
    tab(p, "invoices")
    expect(p.locator("#inv-kept")).to_have_count(0)                               # saved: nothing waits any more
    expect(p.locator("tr[data-doc='A-1']")).to_be_visible()


def test_the_supplier_code_is_dropped_with_another_supplier_after_coming_back(page):  # noqa: F811
    """AION #197: what was remembered for one supplier never goes to another, also in a page that was put aside."""
    p = page
    open_inventory(p)
    add_goods(p, "Jahu")
    for n in ("Esimene", "Teine"):
        assert api(p, "/api/v1/inventory/suppliers", {"code": n.upper(), "name": n})[0] == 201
    tab(p, "invoices")
    p.click("#new-invoice")
    p.select_option("#inv-supplier", label="Esimene")
    p.fill("#inv-no", "B-1")
    p.locator(".inv-sup-name").fill("Nisujahu 25kg")
    p.locator(".inv-item").select_option(label="Jahu (kg)")
    p.locator(".inv-remember input").check()
    tab(p, "stock")
    p.click("#office-tab-today")
    p.evaluate("document.body.dispatchEvent(new Event('change', { bubbles: true }))")   # a change elsewhere on the page
    p.click('[data-tab="invoices"]')
    tab(p, "invoices")
    expect(p.locator(".inv-remember input")).to_be_checked()
    p.select_option("#inv-supplier", label="Teine")
    expect(p.locator(".inv-remember input")).not_to_be_checked()


def test_a_refused_move_can_be_corrected_on_the_spot(page):  # noqa: F811
    """F94: after one refusal the form sent "null" for its key, so every later press failed with „Viga 422“."""
    p = page
    open_inventory(p)
    add_goods(p, "Jahu")
    invoice(p, "A-1", "Jahu")
    tab(p, "warehouses")
    p.fill("#wh-name", "Külmladu")
    p.press("#wh-name", "Enter")
    expect(p.locator("#inv-body")).to_contain_text("Ladu Külmladu lisatud.")
    p.fill("#wh-name", "Baar")
    p.press("#wh-name", "Enter")
    expect(p.locator("#inv-body")).to_contain_text("Ladu Baar lisatud.")
    tab(p, "transfers")
    p.select_option("#tr-to", label="Baar")
    p.fill("#tr-qty", "99")
    p.press("#tr-qty", "Enter")
    expect(p.locator("#tr-msg")).to_have_text("Laos pole nii palju. Vaata laoseisu.")
    focused(p, "#tr-qty")
    p.select_option("#tr-unit", "small")
    p.fill("#tr-qty", "500")                                                      # 500 g
    p.press("#tr-qty", "Enter")
    expect(p.locator("#inv-body")).to_contain_text("Liigutatud 0,5 kg Jahu")
    expect(p.locator(".inv-transfers tbody tr")).to_have_count(1)
    assert p.locator("#tr-to option:checked").inner_text() == "Baar"              # the last choice stays
    focused(p, "#tr-item")

    tab(p, "writeoffs")
    p.select_option("#wo-reason", "other")
    p.fill("#wo-qty", "1")
    p.press("#wo-qty", "Enter")
    expect(p.locator("#wo-msg")).to_have_text("Kirjuta, mis juhtus.")
    focused(p, "#wo-note")
    # the server refuses once (its answer replaced), then the corrected form must go through
    p.route("**/api/v1/inventory/write-offs", lambda r: r.fulfill(status=422, content_type="application/json", body=(
        '{"error": "invalid_inventory", "message": "a write-off needs at least one line"}')) if r.request.method == "POST" else r.continue_())
    p.fill("#wo-note", "kukkus maha")
    p.press("#wo-note", "Enter")
    expect(p.locator("#wo-msg")).to_have_text("Vali kaup ja kirjuta kogus.")
    p.unroute("**/api/v1/inventory/write-offs")
    p.press("#wo-note", "Enter")
    expect(p.locator("#inv-body")).to_contain_text("Maha kantud: Jahu 1 kg")
    expect(p.locator("#wo-reason")).to_have_value("other")


def test_two_recipes_and_a_count_are_kept_while_the_person_looks_around(page):  # noqa: F811
    p = page
    open_inventory(p)
    add_goods(p, "Jahu", "Sool")
    invoice(p, "A-1", "Jahu")
    tab(p, "recipes")
    p.click('.inv-offer[data-offer="Päevasupp"]')
    first = p.locator("#recipe-lines .recipe-line")
    first.first.locator(".inv-item").select_option(label="Jahu (kg)")
    first.first.locator(".inv-qty").fill("20")
    first.first.locator(".inv-qty").press("Enter")
    expect(first).to_have_count(2)
    focused(p, ".recipe-line:nth-child(2) .inv-item")
    other = p.locator('.inv-offer:not([data-offer="Päevasupp"])').first
    other.click()
    expect(p.locator('.inv-offer[data-offer="Päevasupp"]')).to_contain_text("pooleli")
    p.click('.inv-offer[data-offer="Päevasupp"]')
    expect(first.first.locator(".inv-qty")).to_have_value("20")
    p.click("#recipe-save")
    expect(p.locator("#recipe-editor")).to_contain_text("Kehtiv versioon 1")
    expect(p.locator("#inv-kept")).to_have_count(0)
    first.first.locator(".inv-qty").fill("30")
    p.click('[data-tab="stock"]')
    tab(p, "recipes")
    expect(first.first.locator(".inv-qty")).to_have_value("30")
    p.click("#inv-start-over")
    expect(first.first.locator(".inv-qty")).to_have_value("20")

    tab(p, "counts")
    p.click("#cnt-new")
    qty = p.locator(".cnt-qty")
    qty.first.fill("9")
    qty.first.press("Enter")
    p.uncheck("#cnt-blind")                                                       # used to throw the counted amounts away
    expect(p.locator(".inv-count-lines th", has_text="Vahe")).to_be_visible()
    expect(qty.first).to_have_value("9")
    qty.first.fill("8")
    p.click("#cnt-back")
    p.click(".cnt-open")
    expect(qty.first).to_have_value("8")
    qty.first.fill("kaheksa")
    p.click("#cnt-back")
    expect(p.locator("#cnt-view-msg")).to_contain_text("Vigane kogus: Jahu")
    expect(qty.first).to_have_attribute("aria-invalid", "true")
