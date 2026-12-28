"""Owner 07.12 ("tühistus"): an item the kitchen already has leaves the bill only as a void
with a reason (and another manager's PIN for a waiter); the kitchen sees a red void card."""

from __future__ import annotations

from playwright.sync_api import expect

from test_cashier_ui import add, open_drawer, wait_quote
from test_server_auth import auth_server, login, till  # noqa: F401  (fixtures)


def sent_soup(page, n=2):
    page.click('[data-mode="tables"]')
    page.locator("#table-grid .table-card", has_text="Laud 01").click()
    for _ in range(n):
        add(page, "Päevasupp")
    wait_quote(page)
    page.click("#send-button")
    expect(page.locator("#send-button")).to_contain_text("kööki saadetud")


def test_void_a_sent_item_with_a_reason_and_the_kitchen_sees_it(tablet, server):
    open_drawer(tablet)
    sent_soup(tablet, 2)
    row = tablet.locator('#basket-items .cart-row:has-text("Päevasupp")')
    expect(row.locator(".qty-btn").first).to_be_disabled()             # minus cannot take it back
    row.locator(".void-btn").click()
    expect(tablet.locator("#void-confirm")).to_be_disabled()           # reason first
    tablet.locator('.void-reasons [data-reason="OTHER"]').click()
    expect(tablet.locator("#void-confirm")).to_be_disabled()           # "other" needs words
    tablet.fill("#void-text", "külaline lahkus")
    expect(tablet.locator("#void-confirm")).to_be_enabled()
    tablet.locator('.void-reasons [data-reason="CUSTOMER_CHANGED"]').click()
    tablet.click("#void-confirm")
    expect(tablet.locator("#order-message")).to_contain_text("Tühistatud 1 × Päevasupp")
    expect(row.locator(".qty-count")).to_have_text("1")
    tickets = server.api("/api/v1/kitchen/tickets")
    v = next(t for t in tickets if t["void"])
    assert v["lines"][0]["quantity"] == 1 and v["lines"][0]["note"] == "TÜHISTA – klient loobus"
    tablet.click('[data-mode="kitchen"]')
    card = tablet.locator("#kds-grid .ticket.void")
    expect(card).to_contain_text("TÜHISTUS")
    expect(card.locator("li.voided")).to_contain_text("1 × Päevasupp")


def test_voiding_the_last_one_empties_the_line(tablet, server):
    open_drawer(tablet)
    sent_soup(tablet, 1)
    tablet.locator('#basket-items .cart-row:has-text("Päevasupp") .void-btn').click()
    expect(tablet.locator("#void-qty")).to_have_text("1")
    tablet.locator('.void-reasons [data-reason="KITCHEN_ERROR"]').click()
    tablet.click("#void-confirm")
    expect(tablet.locator('#basket-items .cart-row:has-text("Päevasupp")')).to_have_count(0)


def test_a_cashier_needs_another_managers_pin_to_void(till, auth_server):
    login(till, "Kati", "4829")
    open_drawer(till)
    sent_soup(till, 1)
    till.locator('#basket-items .cart-row:has-text("Päevasupp") .void-btn').click()
    till.locator('.void-reasons [data-reason="WRONG_ITEM"]').click()
    expect(till.locator("#void-confirm")).to_be_disabled()             # no manager PIN yet
    till.fill("#approver-pin", "4829")                                   # her own PIN is not an approval
    till.click("#void-confirm")
    expect(till.locator("#modal-content")).to_contain_text("juhataja kinnitus ebaõnnestus")
    till.fill("#approver-pin", "7351")
    till.click("#void-confirm")
    expect(till.locator("#order-message")).to_contain_text("Tühistatud 1 × Päevasupp")
