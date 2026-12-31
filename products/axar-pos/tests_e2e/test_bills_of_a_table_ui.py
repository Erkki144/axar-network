"""Owner 29.12 ("arve jagamine"): at the table each guest pays for what they had, evenly, or any sum; the bill can
be shown before paying. Phone (the waiter) and laptop. Kohv 2,50, Päevasupp 5,90, Mineraalvesi 1,80."""

from playwright.sync_api import expect

from test_cashier_ui import add, open_drawer, wait_quote
from test_table_transfer_ui import card, open_table


def dinner(p):
    open_drawer(p)
    p.click('[data-mode="tables"]')
    open_table(p, "Laud 01", ["Päevasupp", "Päevasupp", "Kohv"])                     # 14,30


def pick(p, name):
    p.locator("#split-pick .pick", has_text=name).click()


def test_each_guest_pays_for_what_they_had(phone, server):
    dinner(phone)
    phone.click("#split-button")                                                      # what is not in the kitchen goes first
    phone.click('[data-how="items"]')
    expect(phone.locator("#split-pay")).to_be_disabled()
    pick(phone, "Päevasupp"); pick(phone, "Kohv")
    expect(phone.locator("#pick-part")).to_have_text("8,40 €")
    expect(phone.locator("#pick-left")).to_have_text("5,90 €")
    phone.click("#split-pay")
    expect(phone.locator("#dialog-title")).to_contain_text("arve 2")
    expect(phone.locator("#bill-remaining")).to_have_text("8,40 €")
    expect(phone.locator(".split-how")).to_have_count(0)                              # this guest only pays
    phone.click("#method-card"); phone.click("#bill-confirm")
    expect(phone.locator("#receipt")).to_contain_text("8,40")
    expect(phone.locator("#next-customer")).to_have_text("Järgmine maksja samas lauas")
    phone.click("#next-customer")                                                     # one dish is left: straight to its payment
    expect(phone.locator("#bill-remaining")).to_have_text("5,90 €")
    phone.click("#method-card"); phone.click("#bill-confirm")
    expect(phone.locator("#next-customer")).to_have_text("Järgmine klient")
    phone.click("#next-customer")
    expect(card(phone, "Laud 01")).to_contain_text("Vaba")
    assert sorted(x["total_cents"] for x in server.api("/api/v1/sales")) == [590, 840]


def test_the_news_of_a_payment_before_its_own_answer_does_not_forget_the_table(phone, server):
    """The till hears of every bill as it changes, its own payment too. When that came before the payment's answer, the till
    said the bill was paid on another device and forgot who else sits at the table (F201)."""
    dinner(phone)
    phone.click("#split-button"); phone.click('[data-how="items"]')
    pick(phone, "Päevasupp"); pick(phone, "Kohv")
    phone.click("#split-pay")
    expect(phone.locator("#bill-remaining")).to_have_text("8,40 €")
    phone.click("#method-card")
    paid = []

    def late(route):
        answer = route.fetch()                                                        # written on the server, the answer is still on its way
        paid.append(answer.status)
        phone.wait_for_timeout(1500)
        said.append(phone.locator("body").inner_text())
        route.fulfill(response=answer)

    said = []
    phone.route("**/api/v1/orders/*/payments", late)
    phone.click("#bill-confirm")
    expect(phone.locator("#receipt")).to_contain_text("8,40")
    assert paid == [201] and "teises seadmes" not in said[0]
    expect(phone.locator("#next-customer")).to_have_text("Järgmine maksja samas lauas")
    phone.click("#next-customer")
    expect(phone.locator("#bill-remaining")).to_have_text("5,90 €")


def test_the_bills_of_a_table_side_by_side_and_back_together(laptop, server):
    dinner(laptop)
    laptop.click("#split-button"); laptop.click('[data-how="items"]')
    pick(laptop, "Päevasupp"); pick(laptop, "Päevasupp")
    expect(laptop.locator("#pick-part")).to_have_text("11,80 €")
    laptop.click("#split-pay")
    expect(laptop.locator("#bill-remaining")).to_have_text("11,80 €")
    laptop.click("#close-modal")                                                      # they pay later
    chips = laptop.locator("#bill-chips [data-bill]")
    expect(chips).to_have_count(2)
    assert laptop.locator("#bill-chips").bounding_box()["height"] >= 48                # whole, not squeezed by the basket
    expect(laptop.locator("#discount-line")).to_be_hidden()                           # nothing was taken off
    expect(chips.nth(0)).to_contain_text("2,50 €")
    expect(chips.nth(1)).to_have_attribute("aria-pressed", "true")
    expect(card(laptop, "Laud 01")).to_contain_text("2 arvet · 3 tk")
    laptop.reload()
    expect(chips.nth(1)).to_have_attribute("aria-pressed", "true")                    # the same bill after a reload
    chips.nth(0).click()
    expect(laptop.locator("#subtotal")).to_have_text("2,50 €")
    expect(laptop.locator("#bill-back")).to_be_hidden()
    # the table's own bill is paid in cash first: the guests' bill keeps the table
    laptop.click("#pay-button"); laptop.click("#confirm-payment")
    expect(laptop.locator("#next-customer")).to_have_text("Järgmine maksja samas lauas")
    laptop.click("#next-customer")
    expect(laptop.locator("#bill-remaining")).to_have_text("11,80 €")
    laptop.click("#close-modal")
    expect(chips).to_have_count(0)
    # and a new split is put back
    laptop.click("#split-button"); laptop.click('[data-how="items"]'); pick(laptop, "Päevasupp"); laptop.click("#split-pay")
    expect(laptop.locator("#bill-remaining")).to_have_text("5,90 €")
    laptop.click("#close-modal"); laptop.click("#bill-back")
    expect(laptop.locator("#order-message")).to_contain_text("tagasi laua arvel")
    expect(chips).to_have_count(0)
    expect(laptop.locator("#subtotal")).to_have_text("11,80 €")


def test_three_people_share_evenly_and_nobody_counts(phone, server):
    dinner(phone)                                                                     # 14,30 / 3 = 4,77
    phone.click("#split-button"); phone.click('[data-how="even"]'); phone.click("#method-card"); phone.click("#people-more")
    expect(phone.locator("#people")).to_have_text("3 inimest")
    for nth, cents in ((1, "4,77"), (2, "4,77"), (3, "4,76")):
        expect(phone.locator("#people-now")).to_have_text(f"Praegu maksab {nth}. inimene")
        expect(phone.locator("#bill-amount")).to_have_value(cents)
        phone.click("#bill-confirm")
    expect(phone.locator("#next-customer")).to_have_text("Järgmine klient")
    assert [x["total_cents"] for x in server.api("/api/v1/sales")] == [1430]


def test_the_guest_sees_the_bill_before_paying(phone, server):
    dinner(phone)
    phone.click("#show-bill")
    expect(phone.locator("#bill-text")).to_contain_text("EI OLE TŠEKK")
    expect(phone.locator("#bill-text")).to_contain_text("14,30")
    expect(phone.locator("#bill-print")).to_be_enabled()
    assert server.api("/api/v1/sales") == []


def test_a_bill_changed_on_another_device_is_not_split_by_an_old_choice(phone, server):
    dinner(phone)
    phone.click("#split-button"); phone.click('[data-how="items"]'); pick(phone, "Kohv")
    expect(phone.locator("#pick-part")).to_have_text("2,50 €")
    phone.route("**/split", lambda r: r.abort())                                      # the answer never comes
    phone.click("#split-pay")
    expect(phone.locator("#modal-content")).to_contain_text("vastus jäi saamata")
    phone.unroute("**/split")
    expect(phone.locator("#split-pay")).to_be_disabled()                              # chosen again, not sent twice
    pick(phone, "Kohv"); phone.click("#split-pay")
    expect(phone.locator("#bill-remaining")).to_have_text("2,50 €")
    expect(phone.locator("#bill-chips [data-bill]")).to_have_count(2)
