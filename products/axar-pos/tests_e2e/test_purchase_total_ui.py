"""Filling a purchase: the sum grows with the lines, the paper is compared, and the list shows the same numbers."""

from __future__ import annotations

from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_stock_forms_ui import add_goods, api, tab


def line(p, i, goods, qty, net, vat):
    row = p.locator(".inv-line").nth(i)
    row.locator(".inv-item").select_option(label=goods)
    row.locator(".inv-qty").fill(qty)
    row.locator(".inv-net").fill(net)
    row.locator(".inv-vat").select_option(vat)


def test_the_paper_is_compared_while_the_invoice_is_filled(page):  # noqa: F811
    p = page
    open_inventory(p)
    add_goods(p, "Jahu", "Kartul")
    tab(p, "invoices")
    p.click("#new-invoice")
    sums, fits = p.locator("#inv-sums"), p.locator("#inv-fits")
    expect(sums).to_contain_text("Kokku km-ta 0,00")
    p.select_option("#inv-supplier", "new")
    p.fill("#inv-new-supplier", "Talu OÜ")
    p.fill("#inv-no", "T-77")
    line(p, 0, "Jahu (kg)", "10", "10,02", "2400")               # VAT 2,4048 -> 2,40
    p.click("#inv-add-line")
    line(p, 1, "Kartul (kg)", "5", "0,52", "2400")               # VAT 0,1248 -> 0,12; on the sum it would be 2,53
    p.fill("#inv-freight", "3,50")
    expect(sums).to_have_text("Kokku km-ta 14,04 € · sh transport 3,50 € · kaubad km-ga 13,06 €", use_inner_text=True)

    p.fill("#inv-paper", "15,04")
    expect(fits).to_have_text("Paberil on 1,00 € rohkem", use_inner_text=True)
    p.click("#inv-save")
    expect(p.locator(".dialog-error")).to_contain_text("Paranda summa")
    expect(p.locator("#inv-paper")).to_be_focused()
    p.click("#inv-add-line")
    line(p, 2, "Kartul (kg)", "1", "1,00", "2400")
    expect(fits).to_have_text("✓ Klapib")
    p.locator(".inv-line").nth(2).get_by_role("button", name="Eemalda rida").click()       # the sum follows a line taken away
    expect(fits).to_have_text("Paberil on 1,00 € rohkem", use_inner_text=True)
    p.fill("#inv-freight", "3,x")
    expect(sums).to_contain_text("ei ole loetav")
    expect(fits).to_have_text("")
    p.fill("#inv-freight", "3,50")
    p.fill("#inv-paper", "14,04")
    expect(fits).to_have_text("✓ Klapib")
    p.click("#inv-save")

    row = p.locator("tr", has_text="T-77").first
    expect(row).to_contain_text("14,04")                          # the list adds up as the form did
    expect(row).to_contain_text("sh transport 3,50")
    expect(row).to_contain_text("13,06")


def test_the_last_price_stands_beside_the_new_one(page):  # noqa: F811
    p = page
    open_inventory(p)
    add_goods(p, "Jahu", "Kartul")
    tab(p, "invoices")

    def start(no, supplier):
        p.click("#new-invoice")
        if p.locator("#inv-supplier option", has_text=supplier).count():
            p.select_option("#inv-supplier", label=supplier)
        else:
            p.select_option("#inv-supplier", "new")
            p.fill("#inv-new-supplier", supplier)
        p.fill("#inv-no", no)

    price = p.locator(".inv-line .inv-price")
    start("T-1", "Talu OÜ")
    line(p, 0, "Jahu (kg)", "10", "20,00", "2400")
    expect(price).to_have_text("Ühiku hind 2,00 €/kg", use_inner_text=True)
    p.click("#inv-save")
    p.get_by_role("button", name="Kinnita ja võta lattu").click()
    expect(p.locator("tr", has_text="T-1").first).to_contain_text("Kinnitatud")

    start("T-2", "Talu OÜ")
    line(p, 0, "Jahu (kg)", "10", "21,00", "2400")
    expect(price).to_contain_text("Ühiku hind 2,10")
    expect(price).to_contain_text("eelmine ost 2,00")
    expect(price).not_to_contain_text("kontrolli")
    p.fill(".inv-line .inv-net", "210,00")                         # the comma in the wrong place
    expect(price).to_contain_text("Hind erineb palju: kontrolli kogust ja summat.")
    p.fill(".inv-line .inv-net", "2,10")
    expect(price).to_contain_text("kontrolli kogust")
    line(p, 0, "Kartul (kg)", "10", "21,00", "2400")               # other goods: nothing known, nothing to compare
    expect(price).to_have_text("Ühiku hind 2,10 €/kg", use_inner_text=True)
    line(p, 0, "Jahu (kg)", "10", "21,00", "2400")
    expect(price).to_contain_text("eelmine ost 2,00")
    p.route("**/last-prices", lambda r: r.abort())                 # no answer: the price of the flour does not stay
    line(p, 0, "Kartul (kg)", "10", "21,00", "2400")
    expect(price).to_have_text("Ühiku hind 2,10 €/kg", use_inner_text=True)
    p.unroute("**/last-prices")
    line(p, 0, "Jahu (kg)", "10", "21,00", "2400")
    expect(price).to_contain_text("eelmine ost 2,00")
    p.select_option("#inv-supplier", "new")                        # another supplier: whose price it was
    expect(price).to_contain_text(", Talu OÜ)")
    p.locator(".inv-line .inv-unit").select_option("new-pack")     # 2 bags of 5 kg: still the price of a kilo
    p.fill(".inv-line .inv-new-pack", "Kott")
    p.fill(".inv-line .inv-new-pack-size", "5")
    p.fill(".inv-line .inv-qty", "2")
    expect(price).to_contain_text("Ühiku hind 2,10")


def test_a_late_answer_never_puts_another_goods_pack_on_the_line(page):  # noqa: F811
    """F109: the packs of the first goods arrive after the person has already chosen the second."""
    p = page
    open_inventory(p)
    add_goods(p, "Jahu", "Kartul")
    ids = {x["name"]: x["id"] for x in api(p, "/api/v1/inventory/items")[1]}
    for name, size in (("Jahu", 5), ("Kartul", 10)):
        assert api(p, f"/api/v1/inventory/items/{ids[name]}/packs", {"name": f"{name} kott", "qty_micro": size * 1_000_000})[0] == 201
    tab(p, "invoices")
    p.click("#new-invoice")
    held = []
    p.route(f"**/inventory/items/{ids['Jahu']}/packs", lambda r: held.append(r))
    row = p.locator(".inv-line").first
    units = row.locator(".inv-unit")
    row.locator(".inv-item").select_option(label="Kartul (kg)")
    expect(units).to_contain_text("Kartul kott")
    row.locator(".inv-item").select_option(label="Jahu (kg)")
    expect(units.locator("option")).to_have_text(["kg"])               # nothing of anybody while it is asked
    row.locator(".inv-item").select_option(label="Kartul (kg)")
    expect(units).to_contain_text("Kartul kott")
    with p.expect_response(lambda r: r.url.endswith(f"/inventory/items/{ids['Jahu']}/packs")):
        held[0].continue_()
    p.wait_for_timeout(250)
    expect(units).to_contain_text("Kartul kott")
    expect(units).not_to_contain_text("Jahu kott")
