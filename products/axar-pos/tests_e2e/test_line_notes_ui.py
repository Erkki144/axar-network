"""Owner 07.12: a note for the kitchen ("ilma sibulata") from the till to the kitchen screen."""

from __future__ import annotations

from playwright.sync_api import expect

from test_cashier_ui import add, open_drawer, wait_quote


def note(page, product_name, text=None, chip=None):
    page.locator(f'#basket-items .cart-row:has-text("{product_name}") .note-btn').click()
    if chip:
        page.locator(".note-chips button", has_text=chip).click()
    if text is not None:
        page.fill("#note-input", text)
    page.click("#note-save")


def test_counter_note_reaches_the_kitchen_screen(tablet, server):
    open_drawer(tablet)
    add(tablet, "Võileib"); add(tablet, "Mineraalvesi 0,5 l")
    expect(tablet.locator('.cart-row:has-text("Mineraalvesi") .note-btn')).to_have_count(0)   # nobody makes water
    note(tablet, "Võileib", chip="ilma sibulata")
    expect(tablet.locator(".cart-note")).to_have_text("↳ ilma sibulata")
    wait_quote(tablet)
    tablet.click("#pay-button"); tablet.fill("#tender-input", "10,00"); tablet.click("#confirm-payment")
    expect(tablet.locator("#order-number")).to_be_visible()
    t = server.api("/api/v1/kitchen/tickets")
    assert t[0]["lines"][0]["note"] == "ilma sibulata"
    tablet.click("#next-customer")
    expect(tablet.locator(".cart-note")).to_have_count(0)                          # next customer: clean basket
    tablet.click('[data-mode="kitchen"]')
    expect(tablet.locator("#kds-grid .ticket-note")).to_have_text("↳ ilma sibulata")


def test_table_note_is_saved_on_the_bill_and_locked_after_sending(phone, server):
    open_drawer(phone)
    phone.click('[data-mode="tables"]')
    phone.locator("#table-grid .table-card", has_text="Laud 01").click()
    add(phone, "Päevasupp"); wait_quote(phone)
    note(phone, "Päevasupp", text="gluteenivaba")
    expect(phone.locator(".cart-note")).to_have_text("↳ gluteenivaba")
    tables = server.api("/api/v1/tables")
    order_id = next(t for t in tables if t["name"] == "Laud 01")["open_order"]["id"]
    assert server.api(f"/api/v1/orders/{order_id}")["lines"][0]["note"] == "gluteenivaba"
    phone.click("#send-button")
    expect(phone.locator("#send-button")).to_contain_text("kööki saadetud")
    expect(phone.locator('.cart-row:has-text("Päevasupp") .note-btn')).to_be_disabled()
    assert server.api("/api/v1/kitchen/tickets")[0]["lines"][0]["note"] == "gluteenivaba"
