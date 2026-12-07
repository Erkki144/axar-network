"""Inventory screens end to end (#14, invoice-based flow): purchase invoice ->
post -> stock -> recipe with live cost -> POS sale -> automatic consumption
visible on the stock card. Real server with the in-process event worker."""

from __future__ import annotations

import time

import pytest
from playwright.sync_api import expect

from conftest import Server
from test_cashier_ui import add, open_drawer, pay


def open_inventory(p):
    """#76: stock lives in the office application, not in the till."""
    p.goto(f"{p.srv.base}/office/")
    p.click("#area-inventory")


def open_till(p):
    p.goto(f"{p.srv.base}/one/")
    p.wait_for_selector("#product-grid .product")


@pytest.fixture
def page(browser, tmp_path):
    srv = Server(tmp_path, {"AXAR_POS_INPROCESS_WORKER": "1"})
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    p = ctx.new_page()
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.goto(f"{srv.base}/one/")
    p.wait_for_selector("#product-grid .product")
    p.srv = srv
    yield p
    assert errors == [], errors
    ctx.close()
    srv.stop()


def test_invoice_to_stock_to_recipe_to_sale(page):
    open_inventory(page)
    # 1) purchase invoice with a NEW supplier and a NEW item, saved as draft
    page.click("#new-invoice")
    page.select_option("#inv-supplier", "new")
    page.fill("#inv-new-supplier", "Talu OÜ")
    page.fill("#inv-no", "A-1001")
    line = page.locator(".inv-line").first
    line.locator(".inv-item").select_option("new")
    line.locator(".inv-new-item").fill("Kartul")
    line.locator(".inv-qty").fill("10")
    line.locator(".inv-net").fill("50,00")
    page.click("#inv-save")
    row = page.locator("tr[data-doc='A-1001']")
    expect(row).to_contain_text("Mustand")
    expect(row).to_contain_text("62,00 €")                          # server: 50 + 24 % VAT
    page.locator('[data-tab="stock"]').click()
    expect(page.locator("#inv-body")).to_contain_text("Laos pole veel midagi")   # a draft moves nothing
    # 2) post it
    page.locator('[data-tab="invoices"]').click()
    page.locator("tr[data-doc='A-1001'] .inv-post").click()
    expect(page.locator("tr[data-doc='A-1001']")).to_contain_text("Kinnitatud")
    # duplicate number is refused
    page.click("#new-invoice")
    page.select_option("#inv-supplier", label="Talu OÜ")
    page.fill("#inv-no", "A-1001")
    page.locator(".inv-line .inv-item").first.select_option(label="Kartul (kg)")
    page.locator(".inv-line .inv-qty").first.fill("1")
    page.locator(".inv-line .inv-net").first.fill("5,00")
    page.click("#inv-save")
    expect(page.locator(".inv-form .dialog-error")).to_contain_text("juba olemas")
    # 3) stock
    page.locator('[data-tab="stock"]').click()
    potato = page.locator("tr[data-item^='KARTUL']")
    expect(potato).to_contain_text("10 kg")
    expect(potato).to_contain_text("50,00 €")
    expect(potato).to_contain_text("5,00 €/kg")
    # 4) recipe with live cost: Päevasupp 0,2 kg potato
    page.locator('[data-tab="recipes"]').click()
    page.locator("button.inv-offer[data-offer='Päevasupp']").click()
    rl = page.locator(".recipe-line").first
    rl.locator("select").select_option(label="Kartul (kg)")
    rl.locator("input").fill("0..2")                                  # typo: the row is named and marked
    expect(page.locator("#recipe-cost")).to_contain_text("Kartul: „0..2“ ei ole kogus")
    expect(rl.locator("input")).to_have_attribute("aria-invalid", "true")
    page.click("#recipe-save")
    expect(page.locator("#recipe-editor")).to_contain_text("Salvestamata: Kartul: „0..2“ ei ole kogus")
    expect(page.locator("#recipe-editor")).not_to_contain_text("Kehtiv versioon")
    rl.locator("input").fill("0,2")
    expect(rl.locator("input")).not_to_have_attribute("aria-invalid", "true")
    expect(page.locator("#cost-per-portion")).to_have_text("1,00 €")
    expect(page.locator("#price-net")).to_have_text("4,76 €")          # 5,90 incl. 24 % VAT
    expect(page.locator("#margin")).to_have_text("3,76 €")
    expect(page.locator("#food-cost")).to_contain_text("21")
    page.click("#recipe-save")
    expect(page.locator("#recipe-editor")).to_contain_text("Kehtiv versioon 1")
    # 5) sell 2 portions at the till
    open_till(page)
    open_drawer(page)
    add(page, "Päevasupp", 2)
    pay(page, "20,00")
    expect(page.locator("#change-due")).to_be_visible()
    page.click("#next-customer")
    # 6) consumption arrives on the stock card (in-process worker, no manual step)
    open_inventory(page)
    page.locator('[data-tab="stock"]').click()
    expect(page.locator("tr[data-item^='KARTUL']")).to_contain_text("9,6 kg", timeout=10_000)
    page.locator("tr[data-item^='KARTUL'] button").click()
    sale = page.locator("tr[data-kind='sale_consumption']")
    expect(sale).to_contain_text("Müük")
    expect(sale).to_contain_text("2,00 €")                            # COGS of 0,4 kg


def _post_invoice(p, doc_no, qty, net, new_item=False):
    open_inventory(p)
    p.locator('[data-tab="invoices"]').click()
    p.click("#new-invoice")
    if new_item:
        p.select_option("#inv-supplier", "new")
        p.fill("#inv-new-supplier", "Talu OÜ")
    else:
        p.select_option("#inv-supplier", label="Talu OÜ")
    p.fill("#inv-no", doc_no)
    line = p.locator(".inv-line").first
    if new_item:
        line.locator(".inv-item").select_option("new")
        line.locator(".inv-new-item").fill("Kartul")
    else:
        line.locator(".inv-item").select_option(label="Kartul (kg)")
    line.locator(".inv-qty").fill(qty)
    line.locator(".inv-net").fill(net)
    p.click("#inv-save")
    p.locator(f"tr[data-doc='{doc_no}'] .inv-post").click()
    expect(p.locator(f"tr[data-doc='{doc_no}']")).to_contain_text("Kinnitatud")


def test_stock_card_redrawn_by_click_and_live_event_at_once_shows_one_table(page, browser):
    """Regression (seen once in CI): the stock card cleared the view, awaited the
    server, then appended. A click and a live 'stock changed' event arriving
    together drew the card twice (two tables, every movement shown twice)."""
    _post_invoice(page, "A-1", "10", "50,00", new_item=True)
    page.locator('[data-tab="stock"]').click()
    expect(page.locator("tr[data-item^='KARTUL']")).to_contain_text("10 kg")

    held = []
    page.route("**/api/v1/inventory/items/*/card", lambda route: held.append(route))
    page.locator("tr[data-item^='KARTUL'] button").click()           # render 1: waits for the server
    deadline = time.monotonic() + 5
    while not held and time.monotonic() < deadline:
        page.wait_for_timeout(50)
    assert len(held) == 1

    other_ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    other = other_ctx.new_page()
    other.srv = page.srv
    _post_invoice(other, "A-2", "1", "5,00")                           # another device: stock changes
    while len(held) < 2 and time.monotonic() < deadline + 10:
        page.wait_for_timeout(50)                                       # render 2 from the live event
    # One posting from another device may send more than one "stock changed" event; each one
    # redraws the open card. What matters: however many answers arrive together, ONE table.
    assert len(held) >= 2, "the live event did not redraw the open card"
    for route in held:                                                  # answers arrive together
        route.continue_()
    page.unroute("**/api/v1/inventory/items/*/card")
    expect(page.locator("tr[data-kind='receipt']")).to_have_count(2)    # A-1 and A-2, once each
    expect(page.locator("table.inv-card")).to_have_count(1)
    other_ctx.close()


def test_refund_puts_sealed_goods_back_and_asks_only_for_stocked_lines(page):
    """#48 slice 1 in the browser: the refund dialog asks what happens to each
    stocked line; sealed goods go back into stock at their cost."""
    import httpx

    from conftest import HEADERS

    srv, mgr = page.srv, {**HEADERS, "X-Role": "manager"}

    def post(path, body):
        r = httpx.post(f"{srv.base}{path}", json=body, headers=mgr, timeout=5)
        assert r.status_code in (200, 201), r.text
        return r.json()

    loc = next(r for r in srv.api("/api/v1/registers") if r["code"] == "KASSA1")["location"]["id"]
    wh = post("/api/v1/inventory/warehouses", {"location_id": loc, "code": "W1", "name": "Ladu", "is_default": True})
    bottle = post("/api/v1/inventory/items", {"sku": "VESIPUDEL", "name": "Vesi pudel", "kind": "resale", "uom": "pcs"})
    sup = post("/api/v1/inventory/suppliers", {"code": "VESI", "name": "Vesi OÜ"})
    doc = post("/api/v1/inventory/documents", {
        "supplier_id": sup["id"], "doc_type": "delivery_note", "doc_no": "V-1", "doc_date": "2026-03-10",
        "warehouse_id": wh["id"], "freight_cents": 0, "matches_document_id": None,
        "lines": [{"item_id": bottle["id"], "qty_micro": 10_000_000, "net_cents": 1000, "vat_rate_bp": 2400}]})
    post(f"/api/v1/inventory/documents/{doc['id']}/post", None)
    water = next(p for p in srv.api("/api/v1/products") if p["sku"] == "VESI")
    post("/api/v1/inventory/sell-item", {"product_id": water["id"], "item_id": bottle["id"]})

    def bottles():
        rows = httpx.get(f"{srv.base}/api/v1/inventory/stock", headers=mgr, timeout=5).json()
        return next(x for x in rows if x["item_id"] == bottle["id"])["qty_micro"] // 1_000_000

    page.reload()
    page.wait_for_selector("#product-grid .product")
    open_drawer(page)
    add(page, "Mineraalvesi 0,5 l", 2)
    add(page, "Kohv")
    pay(page, "10,00")
    page.click("#next-customer")
    for _ in range(50):
        if bottles() == 8:
            break
        time.sleep(0.1)
    assert bottles() == 8

    page.click('[data-mode="manager"]')
    page.locator("#sales-list button", has_text="Tagasta").first.click()
    page.locator('button[aria-label="Tagasta veel: Kohv"]').click()
    expect(page.locator(".refund-disposition")).to_have_count(0)                  # coffee: not stock-tracked
    page.locator('button[aria-label="Tagasta veel: Mineraalvesi 0,5 l"]').click()
    sel = page.locator('.refund-disposition')
    expect(sel).to_have_count(1)
    page.fill("#refund-reason", "pudel avamata")
    expect(page.locator("#confirm-refund")).to_be_disabled()                      # the cashier must choose
    sel.select_option("restock")
    page.click("#confirm-refund")
    expect(page.locator("#refund-paid")).to_be_visible()
    for _ in range(50):
        if bottles() == 9:
            break
        time.sleep(0.1)
    assert bottles() == 9                                                          # one sealed bottle back


def test_stock_view_and_card_keep_same_item_separate_by_warehouse(page):
    """Use synthetic API data to test how Office presents a multi-warehouse SKU."""
    def warehouse_row(warehouse_id, qty, value):
        return dict(item_id=501, sku="DEMO-WATER", name="Vesi", uom="pcs",
                    warehouse_id=warehouse_id, qty_micro=qty * 1_000_000,
                    value_cents=value, unit_cost_micro=100_000_000, negative=qty < 0)

    page.route("**/inventory/warehouses", lambda route: route.fulfill(json=[
        {"id": 10, "name": "Keskladu"}, {"id": 20, "name": "Punkt A"},
    ]))
    page.route("**/inventory/stock", lambda route: route.fulfill(json=[
        warehouse_row(10, 8, 800), warehouse_row(20, -2, -200),
    ]))
    page.route("**/inventory/items/501/card", lambda route: route.fulfill(json=[
        dict(warehouse_id=10, kind="receipt", business_date="2026-12-01",
             qty_micro=8_000_000, value_cents=800),
        dict(warehouse_id=20, kind="sale_consumption", business_date="2026-12-02",
             qty_micro=-2_000_000, value_cents=-200, cogs_cents=200),
    ]))
    open_inventory(page)
    page.locator('[data-tab="stock"]').click()
    rows = page.locator(".inv-stock tbody tr")
    expect(rows).to_have_count(2)
    expect(page.locator(".inv-total")).to_contain_text("6,00 €")
    page.get_by_label("Kogus", exact=True).select_option("minus")
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("Punkt A")
    expect(page.locator(".inv-total")).to_contain_text("−2,00 €")
    page.get_by_label("Ladu", exact=True).select_option("10")
    expect(page.locator("#inv-body")).to_contain_text("saldosid ei ole")
    page.get_by_label("Ladu", exact=True).select_option("20")
    page.get_by_role("button", name="Laokaart: Vesi, Punkt A").click()
    expect(page.locator(".inv-card tbody tr")).to_have_count(1)
    expect(page.locator(".inv-card")).to_contain_text("Müük")
    expect(page.locator(".inv-card")).not_to_contain_text("Vastuvõtt")
    page.get_by_role("button", name="← Laoseis").click()
    expect(page.get_by_label("Ladu", exact=True)).to_have_value("20")
    expect(page.get_by_label("Kogus", exact=True)).to_have_value("minus")
