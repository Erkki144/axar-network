"""Owner 07.12 ("osa saan maksta sulas ja osa kaardiga. kööki infot ei saa saata"):
the till works like a real one – Cash and Card side by side, a split bill (part cash, the
rest by card) in a few taps, counter orders reach the kitchen / bar with an order number
once paid, and the kitchen screen shows each station only its own items."""

from __future__ import annotations

from playwright.sync_api import expect

from test_cashier_ui import add, open_drawer, sales, wait_quote


def tickets(server):
    return server.api("/api/v1/kitchen/tickets")


def test_counter_sale_paid_cash_goes_to_kitchen_and_bar_with_an_order_number(phone, server):
    open_drawer(phone)
    add(phone, "Latte"); add(phone, "Võileib"); add(phone, "Mineraalvesi 0,5 l"); wait_quote(phone)
    expect(phone.locator("#kitchen-hint")).to_contain_text("köögile ja baarile")
    phone.click("#pay-button"); phone.fill("#tender-input", "20,00"); phone.click("#confirm-payment")
    expect(phone.locator("#order-number")).to_have_text("#1")
    expect(phone.locator("#kitchen-sent")).to_contain_text("saadeti kööki ja baari")
    t = tickets(server)
    assert len(t) == 1 and t[0]["express"] is True and t[0]["order_id"] is None
    assert sorted((ln["name"], ln["station"]) for ln in t[0]["lines"]) == [("Latte", "bar"), ("Võileib", "kitchen")]


def test_card_button_charges_the_whole_basket_and_sends_it_to_the_bar(phone, server):
    open_drawer(phone)
    add(phone, "Kohv", 2); wait_quote(phone)
    phone.click("#card-button")
    expect(phone.locator("#bill-confirm")).to_have_text("Saada terminali 5,00 €")
    phone.click("#bill-confirm")
    expect(phone.locator("#kitchen-sent")).to_contain_text("saadeti baari")
    s = sales(server)
    assert len(s) == 1 and s[0]["payment_method"] == "card"
    assert len(tickets(server)) == 1


def test_counter_items_only_never_make_a_ticket(phone, server):
    open_drawer(phone)
    add(phone, "Mineraalvesi 0,5 l"); wait_quote(phone)
    expect(phone.locator("#kitchen-hint")).to_be_hidden()
    phone.click("#pay-button"); phone.fill("#tender-input", "5,00"); phone.click("#confirm-payment")
    expect(phone.locator("#receipt")).to_contain_text("1,80")
    expect(phone.locator("#kitchen-sent")).to_have_count(0)
    assert tickets(server) == []


def test_table_split_five_euro_cash_then_the_rest_by_card(phone, server):
    open_drawer(phone)
    phone.click('[data-mode="tables"]')
    phone.locator("#table-grid .table-card", has_text="Laud 01").click()
    add(phone, "Päevasupp", 2); add(phone, "Mineraalvesi 0,5 l"); wait_quote(phone)    # 11,80 + 1,80
    expect(phone.locator("#send-button")).to_contain_text("Saada kööki (2)")         # water is not made anywhere
    phone.click("#split-button")                                                     # unsent food goes out first
    expect(phone.locator("#bill-remaining")).to_have_text("13,60 €")
    phone.fill("#bill-amount", "5,00")
    expect(phone.locator("#cash-quick")).to_contain_text("Täpne 5,00 €")
    phone.locator("#cash-quick button", has_text="10,00 €").click()
    expect(phone.locator("#bill-change")).to_have_text("5,00 €")
    phone.click("#bill-confirm")
    expect(phone.locator("#bill-remaining")).to_have_text("8,60 €")
    expect(phone.locator("#method-card")).to_have_attribute("aria-pressed", "true")  # the rest: card preselected
    expect(phone.locator("#bill-confirm")).to_have_text("Saada terminali 8,60 €")
    phone.click("#bill-confirm")
    expect(phone.locator("#receipt")).to_contain_text("13,60")
    s = sales(server)
    assert len(s) == 1 and s[0]["payment_method"] == "mixed" and s[0]["total_cents"] == 1360
    t = tickets(server)
    assert len(t) == 1 and [ln["name"] for ln in t[0]["lines"]] == ["Päevasupp"]


def test_unchanged_live_bill_refresh_preserves_cashier_input(phone, server):
    # Drive a real bill refresh at a deterministic point in the typing, while
    # keeping the order and bill APIs unchanged.
    phone.add_init_script(r"""(() => {
      const fetchOriginal = window.fetch.bind(window);
      window.billRefreshes = 0;
      window.fetch = async (...args) => {
        const path = new URL(args[0], location.href).pathname;
        if (path === '/api/v1/events/stream') {
          return new Response(new ReadableStream({
            start(controller) {
              window.refreshTable = () => controller.enqueue(new TextEncoder().encode(
                'event: order.updated\nid: 1\ndata: {}\n\n'));
            },
          }));
        }
        const response = await fetchOriginal(...args);
        if (path.endsWith('/bill')) {
          const parse = response.json.bind(response);
          response.json = async () => {
            const data = await parse();
            setTimeout(() => { window.billRefreshes++; }, 0);
            return data;
          };
        }
        return response;
      };
    })()""")
    phone.reload()
    phone.wait_for_function("typeof window.refreshTable === 'function'")
    open_drawer(phone)
    phone.click('[data-mode="tables"]')
    phone.locator("#table-grid .table-card", has_text="Laud 01").click()
    add(phone, "Päevasupp", 2); add(phone, "Mineraalvesi 0,5 l"); wait_quote(phone)
    phone.click("#split-button")
    expect(phone.locator("#bill-remaining")).to_have_text("13,60 €")
    phone.wait_for_function("window.billRefreshes >= 1")
    amount = phone.locator("#bill-amount")
    amount.fill("5,00")
    expect(phone.locator("#cash-quick")).to_contain_text("Täpne 5,00 €")
    before = phone.evaluate("window.billRefreshes")
    phone.evaluate("window.refreshTable()")
    phone.wait_for_function("(before) => window.billRefreshes > before", arg=before)
    expect(amount).to_be_focused()
    expect(amount).to_have_value("5,00")
    expect(phone.locator("#cash-quick")).to_contain_text("Täpne 5,00 €")
    assert sales(server) == []


def test_an_even_split_shares_the_bill(phone, server):
    open_drawer(phone)
    phone.click('[data-mode="tables"]')
    phone.locator("#table-grid .table-card", has_text="Laud 02").click()
    add(phone, "Kohv", 4); wait_quote(phone)                                         # 10,00
    phone.click("#split-button")
    phone.click("#method-card")
    phone.click('[data-how="even"]')                                                  # two people by default
    expect(phone.locator("#bill-amount")).to_have_value("5,00")
    phone.click("#bill-confirm")
    expect(phone.locator("#bill-remaining")).to_have_text("5,00 €")


def test_kitchen_screen_filters_by_station(tablet, server):
    open_drawer(tablet)
    add(tablet, "Latte"); add(tablet, "Võileib"); wait_quote(tablet)
    tablet.click("#pay-button"); tablet.fill("#tender-input", "10,00"); tablet.click("#confirm-payment")
    expect(tablet.locator("#order-number")).to_be_visible()
    tablet.click("#next-customer")
    tablet.click('[data-mode="kitchen"]')
    card = tablet.locator("#kds-grid .ticket").first
    expect(card).to_contain_text("Tellimus #1")
    expect(card).to_contain_text("LETT")
    tablet.click('[data-station="bar"]')
    expect(card).to_contain_text("Latte")
    expect(card).not_to_contain_text("Võileib")
    tablet.click('[data-station="kitchen"]')
    expect(card).to_contain_text("Võileib")
    expect(card).not_to_contain_text("Latte")


def test_pickup_screen_shows_the_number_until_it_is_handed_over(browser, server):
    """Owner 08.12: the customer display at the counter – numbers only, from paid to handed over."""
    pages = []
    for _ in range(3):
        ctx = browser.new_context(viewport={"width": 1024, "height": 768})
        p = ctx.new_page(); p.goto(f"{server.base}/one/"); p.wait_for_selector("#product-grid .product")
        pages.append(p)
    till, kitchen, screen = pages
    screen.click('[data-mode="pickup"]')
    expect(screen.locator("#pickup-preparing")).to_contain_text("—")
    open_drawer(till)
    add(till, "Võileib"); wait_quote(till)
    till.click("#pay-button"); till.fill("#tender-input", "20,00"); till.click("#confirm-payment")
    expect(till.locator("#order-number")).to_have_text("#1")
    expect(screen.locator("#pickup-preparing li")).to_have_text(["1"], timeout=10_000)
    expect(screen.locator("#pickup-board")).not_to_contain_text("Võileib")      # numbers only
    kitchen.click('[data-mode="kitchen"]')
    card = kitchen.locator('.ticket[data-ticket="1"]')
    card.locator(".ticket-ready").click()
    expect(screen.locator("#pickup-ready li")).to_have_text(["1"], timeout=10_000)
    card.locator(".ticket-served").click()
    expect(card).to_contain_text("VÄLJA ANTUD")
    expect(card.locator(".ticket-recall")).to_have_count(0)
    expect(screen.locator("#pickup-ready li")).to_have_text(["—"], timeout=10_000)
    for p in pages:
        p.context.close()


def test_phone_search_enter_and_sticky_card_charge_once(phone, server):
    phone.set_viewport_size({"width": 320, "height": 720})
    open_drawer(phone)
    search = phone.locator("#product-search")
    search.fill("Koh")
    search.press("Enter")
    expect(phone.locator("#mini-cart")).to_be_hidden()
    search.fill("RAAMAT")
    search.press("Enter")
    wait_quote(phone)
    expect(phone.locator("#mini-total")).to_have_text("15,99 €")
    expect(phone.locator("#mini-pay")).to_contain_text("16,00 €")
    for selector in ("#mini-view", "#mini-card", "#mini-pay"):
        btn = phone.locator(selector)
        expect(btn).to_be_in_viewport()
        rect = btn.bounding_box()
        assert rect["height"] >= 48 and rect["x"] >= 0 and rect["x"] + rect["width"] <= 320
    phone.click("#mini-card")
    expect(phone.locator("#bill-confirm")).to_have_text("Saada terminali 15,99 €")
    assert sales(server) == []
    phone.click("#bill-confirm")
    expect(phone.locator("#receipt")).to_contain_text("15,99")
    result, = sales(server)
    assert (result["payment_method"], result["total_cents"]) == ("card", 1599)
