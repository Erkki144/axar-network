"""A whole cafe day, simulated end to end in the real browser with real identity.

Owner request (07.12): build the object in the mind, run it, watch how the
parts work together, find the faults, fix them, and only then build it. This
is that run, kept as a test so every change is simulated again:

cashier PIN login -> open the drawer -> express cash sale -> express card
sale -> table order paid
by card -> the sales list shows how each sale was paid and offers a receipt
copy -> a card sale is offered only as a refund to the card, never as cash
(#48 slice 2) -> cash refund approved by the manager's PIN -> the cashier
closes the shift with a variance and is asked for the manager's PIN at once
-> OFFICE: the shift is closed and red, the log names people and tills.

Every HTTP answer >= 400 during the normal day is a fault (a 403 or 404 that
the UI provokes on purpose is noise to the person and a hidden failure).
"""

from __future__ import annotations

from playwright.sync_api import expect

from test_cashier_ui import add, open_drawer, wait_quote
from test_server_auth import _office_login, auth_server, login, till  # noqa: F401  (fixtures)


def test_a_whole_day_runs_without_a_single_failed_request(till, auth_server):
    p = till
    failed = []
    p.on("response", lambda r: failed.append(f"{r.status} {r.request.method} {r.url}") if r.status >= 400 else None)

    login(p, "Kati", "4829")
    expect(p.locator("#cashier-name")).to_have_text("Kati")
    open_drawer(p, "100,00")

    # Express: Kohv + Latte, the exact amount is already filled in.
    add(p, "Kohv"); add(p, "Latte"); wait_quote(p)
    p.click("#pay-button")
    expect(p.locator("#tender-input")).to_have_value("6,30")
    p.click("#confirm-payment")
    expect(p.locator("#change-due")).to_have_text("Tagasi 0,00 €")
    p.click("#next-customer")

    # Express by card (S1): no table needed, the basket empties after the receipt.
    add(p, "Kohv"); wait_quote(p)
    p.click("#split-button"); p.click("#method-card"); p.click("#bill-confirm")
    expect(p.locator("#receipt")).to_contain_text("2,50")
    p.click("#next-customer")
    expect(p.locator("#basket-count")).to_have_text("0")

    # Table: two coffees paid by (simulated) card.
    p.click('[data-mode="tables"]')
    p.locator("#table-grid .table-card").first.click()
    add(p, "Kohv", 2); wait_quote(p)
    p.click("#split-button"); p.click("#method-card"); p.click("#bill-confirm")
    expect(p.locator("#receipt")).to_contain_text("5,00")
    p.click("#next-customer")

    # The shift view: own shift for a cashier (no red "forbidden" box), how each sale was paid.
    p.click('[data-mode="manager"]')
    expect(p.locator("#report")).to_contain_text("Sularaha kassas (oodatud)")
    expect(p.locator("#report .pay-state.error")).to_have_count(0)
    card_row = p.locator("#sales-list tr", has_text="Kaart").first
    # #48 slice 2: a card sale is refunded to the card (never as cash from the drawer).
    expect(card_row.locator("button", has_text="Tagasta kaardile")).to_have_count(1)
    expect(card_row.locator("button", has_text="Tagasta…")).to_have_count(0)
    card_row.locator("button.sale-receipt").click()                   # receipt copy for the customer
    expect(p.locator("#receipt-copy")).to_contain_text("KOKKU")
    p.locator("#modal-content button", has_text="Sulge").click()

    # Cash refund of one coffee, approved by the manager's PIN.
    p.locator("#sales-list tr", has_text="Sularaha").locator("button", has_text="Tagasta").click()
    p.locator('#modal-content button[aria-label^="Tagasta veel"]').first.click()
    p.fill("#refund-reason", "klient ei soovinud")
    p.fill("#approver-pin", "7351")
    p.click("#confirm-refund")
    expect(p.locator("#refund-paid")).to_have_text("Välja 2,50 €")
    p.click("#close-modal")

    # Close with 1,00 € missing: the manager PIN is asked at once, not after a refused try.
    p.click('[data-mode="manager"]')
    p.click("#close-drawer")
    p.fill("#counted-input", "102,80")                                 # expected 100 + 6,30 - 2,50 = 103,80
    p.click("#close-next")
    expect(p.locator("#approver-pin")).to_be_visible()
    p.fill("#approver-pin", "7351")
    p.click("#confirm-close")
    expect(p.locator("#modal-content")).to_contain_text("Kassa suletud")
    expect(p.locator("#modal-content")).to_contain_text("vahe −1,00 €")

    # OFFICE afterwards.
    office = p.context.new_page()
    _office_login(office, auth_server)
    office.click("#office-tab-shifts")
    row = office.locator("#shift-list .recon-row").first
    expect(row).to_have_class("recon-row fail")
    expect(row.locator('[data-fig="variance"] dd')).to_have_text("−1,00 €")
    expect(row).to_contain_text("avas Kati, sulges Kati")
    office.click("#office-tab-log")
    expect(office.locator('#log-list li[data-event="approval.drawer_close"]').first).to_contain_text("kes: Mart")
    expect(office.locator("#log-list")).not_to_contain_text("approval=")
    expect(office.locator("#log-list")).to_contain_text("kassad: Kassa 1, Kassa 2")
    office.close()

    assert failed == [], failed
