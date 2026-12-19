"""#60 UX: the cash quick buttons must never be a trap.

Found 19.12 in a live till: the sale payment dialog offered fixed 10 / 20 / 50 €
buttons. For a 63,95 € basket all three are below the total, so every tap only
produced "Sularahast ei piisa." and there was no one-tap way to take a 100 €
note - the cashier had to type the amount. The bill dialog already had
``cashSuggestions()``; the sale dialog did not use it, and the helper stopped at
four values, so the next note above a large bill was missing there too.

Now both dialogs offer the exact total, the next rounded 5 € and the next euro
notes, always at or above the total. The server still computes every amount:
the button only fills the tender field the cashier could have typed.
"""

from __future__ import annotations

from playwright.sync_api import Page, expect

from test_cashier_ui import add, open_drawer, sales, wait_quote


def quick_cents(page: Page) -> list[int]:
    return page.eval_on_selector_all(
        "#payment-quick button", "els => els.map(e => Number(e.dataset.cents))")


def quick_labels(page: Page) -> list[str]:
    return page.eval_on_selector_all(
        "#payment-quick button", "els => els.map(e => e.textContent.trim())")


def test_a_large_bill_offers_the_next_note_instead_of_three_useless_buttons(tablet, server):
    open_drawer(tablet)
    add(tablet, "Raamat", 4)                     # 4 x 15,99 = 63,96 -> 63,95 cash
    wait_quote(tablet)
    expect(tablet.locator("#total")).to_have_text("63,95 €")
    tablet.click("#pay-button")

    due = 6395
    cents = quick_cents(tablet)
    assert cents and cents[0] == due, cents                       # exact total first
    assert all(c >= due for c in cents), cents                    # no button can only say "not enough"
    assert 10_000 in cents, cents                                 # a 100 € note is one tap
    expect(tablet.locator("#payment-quick button").first).to_have_text("Täpne 63,95 €")

    tablet.locator("#payment-quick button", has_text="100,00 €").click()
    expect(tablet.locator("#tender-input")).to_have_value("100,00")
    expect(tablet.locator("#change-preview")).to_have_text("36,05 €")
    expect(tablet.locator("#confirm-payment")).to_be_enabled()

    tablet.click("#confirm-payment")
    expect(tablet.locator("#change-due")).to_contain_text("Tagasi 36,05 €")
    rows = sales(server)
    assert len(rows) == 1
    assert rows[0]["total_cents"] == 6396      # 4 x 15,99, the exact amount
    assert rows[0]["cash_due_cents"] == due    # 63,95 after 5-cent cash rounding


def test_a_small_bill_keeps_the_familiar_notes_and_always_offers_the_exact_amount(tablet, server):
    open_drawer(tablet)
    add(tablet, "Kohv")                          # 2,50 €
    wait_quote(tablet)
    tablet.click("#pay-button")

    due = 250
    assert quick_cents(tablet) == [250, 500, 1000, 2000, 5000]
    assert quick_labels(tablet) == ["Täpne 2,50 €", "5,00 €", "10,00 €", "20,00 €", "50,00 €"]

    tablet.locator("#payment-quick button", has_text="5,00 €").click()
    expect(tablet.locator("#tender-input")).to_have_value("5,00")
    expect(tablet.locator("#change-preview")).to_have_text("2,50 €")

    tablet.click("#confirm-payment")
    expect(tablet.locator("#change-due")).to_contain_text("Tagasi 2,50 €")
    assert len(sales(server)) == 1
