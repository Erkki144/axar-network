"""Owner 07.12 ("allahindlus"): % off a table bill line with a reason, shown in the
basket, charged by the server and printed on the receipt; above the limit another
manager types their PIN."""

from __future__ import annotations

from playwright.sync_api import expect

from test_cashier_ui import add, open_drawer, wait_quote
from test_server_auth import auth_server, login, till  # noqa: F401  (fixtures)


def table(page, items):
    page.click('[data-mode="tables"]')
    page.locator("#table-grid .table-card", has_text="Laud 01").click()
    for name, n in items:
        add(page, name, n)
    wait_quote(page)


def test_staff_discount_on_a_line_is_charged_and_printed(phone, server):
    open_drawer(phone)
    table(phone, [("Päevasupp", 2), ("Mineraalvesi 0,5 l", 1)])                    # 11,80 + 1,80
    expect(phone.locator("#total")).to_have_text("13,60 €")
    phone.locator('#basket-items .cart-row:has-text("Päevasupp") .discount-btn').click()
    expect(phone.locator("#discount-save")).to_be_disabled()                       # % and reason first
    phone.locator('.discount-pcts [data-pct="20"]').click()
    expect(phone.locator("#discount-save")).to_be_disabled()
    phone.locator('.discount-reasons [data-reason="STAFF"]').click()
    phone.click("#discount-save")
    expect(phone.locator("#order-message")).to_contain_text("Soodustus 20 % antud")
    row = phone.locator('#basket-items .cart-row:has-text("Päevasupp")')
    expect(row.locator(".cart-discount")).to_have_text("Soodustus −20 % · töötaja")
    expect(row.locator(".discount-btn")).to_have_text("−20 %")
    wait_quote(phone)
    expect(phone.locator("#subtotal")).to_have_text("11,24 €")                      # 11,80 − 2,36 + 1,80
    expect(phone.locator("#total")).to_have_text("11,25 €")                         # cash rounds to 5 cents
    phone.click("#card-button")
    expect(phone.locator("#bill-remaining")).to_have_text("11,24 €")
    phone.click("#bill-confirm")
    expect(phone.locator("#receipt")).to_contain_text("Soodustus 20% töötaja")
    expect(phone.locator("#receipt")).to_contain_text("11,24")
    s = server.api("/api/v1/sales")
    assert s[0]["total_cents"] == 1124


def test_removing_the_discount_restores_the_price(phone, server):
    open_drawer(phone)
    table(phone, [("Päevasupp", 1)])
    phone.locator('#basket-items .cart-row:has-text("Päevasupp") .discount-btn').click()
    phone.locator('.discount-pcts [data-pct="100"]').click()
    phone.locator('.discount-reasons [data-reason="COMPLAINT"]').click()
    phone.click("#discount-save")
    wait_quote(phone)
    expect(phone.locator("#total")).to_have_text("0,00 €")
    phone.locator('#basket-items .cart-row:has-text("Päevasupp") .discount-btn').click()
    phone.click("#discount-remove")
    wait_quote(phone)
    expect(phone.locator("#total")).to_have_text("5,90 €")


def test_above_the_limit_another_manager_types_their_pin(till, auth_server):
    login(till, "Kati", "4829")
    open_drawer(till)
    table(till, [("Päevasupp", 1)])
    till.locator('#basket-items .cart-row:has-text("Päevasupp") .discount-btn').click()
    till.locator('.discount-pcts [data-pct="10"]').click()
    till.locator('.discount-reasons [data-reason="REGULAR"]').click()
    expect(till.locator("#approver-pin")).to_have_count(0)                         # within her limit
    till.locator('.discount-pcts [data-pct="25"]').click()
    expect(till.locator("#discount-save")).to_be_disabled()                        # needs a manager now
    till.fill("#approver-pin", "4829")                                               # her own PIN is no approval
    till.click("#discount-save")
    expect(till.locator("#modal-content")).to_contain_text("juhataja kinnitus ebaõnnestus")
    till.fill("#approver-pin", "7351")
    till.click("#discount-save")
    expect(till.locator("#order-message")).to_contain_text("Soodustus 25 % antud")
