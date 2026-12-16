"""#60 full day (owner 15.12): one shift, every way of paying, the till's X report, the shift
close and the office Z report. Each figure the person sees is compared with a value worked out
by hand. The server's own numbers are never trusted for that.

The day, at a till on a phone (prices include 24 % VAT, VAT half-up per line):

  float                                       50,00
  1  quick sale, cash, exact:  2 x Kohv 2,50 + Latte 3,80        =  8,80  VAT 0,97 + 0,74 = 1,71
  2  quick sale, card:         Päevasupp 5,90                    =  5,90  VAT 1,14
  3  Laud 01, one bill split:  2 x Päevasupp 5,90 + 2 x Kohv 2,50 = 16,80  VAT 2,28 + 0,97 = 3,25
       10,00 cash (customer gives 20,00, change 10,00)  +  6,80 card

  3 sales · gross 31,50 · VAT 6,10
  cash: 2 sales (1, 3), 8,80 + 10,00 = 18,80 · card: 2 sales (2, 3), 5,90 + 6,80 = 12,70
  expected in the till: 50,00 + 18,80 = 68,80; counted 68,80; variance 0,00

The X report shows these figures mid-shift. The shift then closes on an exact count. The Z
report shows the same day frozen once, as Z nr 1, and the reconciliation finds no fault.
"""

from __future__ import annotations

from playwright.sync_api import expect

from test_bill_payments_ui import table_with, tender
from test_cashier_ui import add, drawer_action, open_drawer, sales, wait_quote

GROSS, VAT, CASH, CARD, FLOAT = 3150, 610, 1880, 1270, 5000


def eur(cents: int) -> str:
    return f"{cents // 100},{cents % 100:02d} €"


def row(report, key):
    return report.locator(f'[data-row="{key}"]')


def cells(report, key, *values):
    """The row's number cells, exactly (a count of "2" must not match the 2 inside "12,70")."""
    expect(row(report, key).locator("td")).to_have_text(list(values))


def test_a_full_day_every_tender_x_report_shift_close_and_z(phone, server, browser):
    errors: list[str] = []
    phone.on("pageerror", lambda e: errors.append(str(e)))
    open_drawer(phone, "50,00")

    # 1 quick sale, cash, the exact amount is filled in
    add(phone, "Kohv", 2); add(phone, "Latte"); wait_quote(phone)
    phone.click("#pay-button")
    expect(phone.locator("#tender-input")).to_have_value("8,80")
    phone.click("#confirm-payment")
    expect(phone.locator("#change-due")).to_have_text("Tagasi 0,00 €")
    phone.click("#next-customer")

    # 2 quick sale by (simulated) card
    add(phone, "Päevasupp"); wait_quote(phone)
    phone.click("#split-button"); phone.click("#method-card"); phone.click("#bill-confirm")
    expect(phone.locator("#receipt")).to_contain_text("5,90")
    phone.click("#next-customer")

    # 3 a table bill paid part cash, part card
    table_with(phone, "Laud 01", "Päevasupp", 2)
    add(phone, "Kohv", 2); wait_quote(phone)
    expect(phone.locator("#basket-count")).to_have_text("4")
    phone.click("#split-button")
    expect(phone.locator("#bill-total")).to_have_text("16,80 €")
    tender(phone, "cash", "10,00", tendered="20,00")
    expect(phone.locator("#bill-remaining")).to_have_text("6,80 €")
    tender(phone, "card", "6,80")
    expect(phone.locator("#receipt")).to_contain_text("16,80")
    expect(phone.locator("#change-due")).to_have_text("Tagasi 10,00 €")
    phone.click("#next-customer")
    phone.click('[data-mode="tables"]')
    expect(phone.locator("#table-grid .table-card", has_text="Laud 01")).to_contain_text("Vaba")

    # the server's documents agree with the hand figures (before any report is read)
    s = sales(server)
    assert sorted(x["total_cents"] for x in s) == [590, 880, 1680]
    assert sum(x["total_cents"] for x in s) == GROSS

    # X report mid-shift: by payment method, cash expected in the till
    drawer_action(phone, "x-report")
    x = phone.locator("#closing-report")
    expect(x).to_have_attribute("data-kind", "X")
    cells(x, "count", "3")
    cells(x, "gross", eur(GROSS))
    cells(x, "vat", eur(VAT))
    cells(x, "net", eur(GROSS))
    cells(x, "m-cash", "2", eur(CASH), "0,00 €")
    cells(x, "m-card", "2", eur(CARD), "0,00 €")
    cells(x, "m-transfer", "0", "0,00 €", "0,00 €")
    expect(x.locator("tfoot")).to_contain_text(eur(CASH + CARD))
    expect(x.locator('[data-row^="cash-"]', has_text="Oodatud kassas")).to_contain_text(eur(FLOAT + CASH))
    phone.click("#x-back")

    # the cashier closes the shift on an exact count
    phone.click("#menu-close-drawer")
    phone.fill("#counted-input", eur(FLOAT + CASH).removesuffix(" €"))
    phone.click("#close-next")
    phone.click("#confirm-close")
    expect(phone.locator("#modal-content")).to_contain_text("Kassa suletud")

    # the office closes the day: Z nr 1 with the same figures, frozen
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    office = ctx.new_page()
    office.on("pageerror", lambda e: errors.append(str(e)))
    office.goto(f"{server.base}/office/")
    office.click("#office-tab-shifts")
    place = office.locator("#z-section .z-place").first
    loc = place.get_attribute("data-location")
    office.click(f"#z-close-{loc}")
    office.click(f"#z-confirm-{loc}")
    z = office.locator("#closing-report")
    expect(z).to_contain_text("Z-aruanne nr 1")
    cells(z, "count", "3")
    cells(z, "gross", eur(GROSS))
    cells(z, "vat", eur(VAT))
    cells(z, "m-cash", "2", eur(CASH), "0,00 €")
    cells(z, "m-card", "2", eur(CARD), "0,00 €")
    shift = z.locator('[data-row^="shift-"]')
    expect(shift).to_have_count(1)                                   # sales, expected, counted, variance
    expect(shift.locator("td")).to_have_text(["3", eur(FLOAT + CASH), eur(FLOAT + CASH), "0,00 €"])

    # the reconciliation finds no fault in the day
    office.click("#office-tab-recon")
    office.click("#recon-run")
    expect(office.locator("#recon-list .recon-row").first).to_be_visible()
    expect(office.locator("#recon-list .recon-row.fail")).to_have_count(0)
    assert errors == [], errors
    ctx.close()
