"""UX gate step 4b (owner 15.12, #60): the till recovers from a lost connection on its own.

L1: a quote lost to the network left "Hinda ei saanud serverist" and Pay disabled until the
    cashier changed the basket. Now the till asks again by itself (every 3 s, and at once on the
    browser's `online` event) without touching the basket.
L2: when the server could not be reached while the till loaded, a tap on a view (Kiirmüük,
    Lauad, ...) replaced the reason and the retry button with an empty menu saying
    "Tooteid ei leitud. Proovi teist otsingut.", and the till never loaded without a reload.
    Now the reason and the retry stay, and the till loads on its own once the server answers.
Measured at 1024x768 on the real server (SQLite, demo seed)."""

from __future__ import annotations

import time

import pytest
from playwright.sync_api import expect

from test_cashier_ui import add, open_drawer, pay, sales, wait_quote


@pytest.fixture
def till(browser, server):
    ctx = browser.new_context(viewport={"width": 1024, "height": 768})
    p = ctx.new_page()
    errors: list[str] = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    yield p
    assert errors == [], errors
    ctx.close()


def test_till_that_could_not_load_keeps_the_reason_and_loads_on_its_own(till, server):
    p = till
    p.route("**/api/**", lambda r: r.abort())
    p.goto(f"{server.base}/one/")
    root = p.locator("#view-root")
    expect(root).to_contain_text("Serveriga ei saanud ühendust")
    expect(p.locator("#register-name")).to_have_text("Serveriga ühendus puudub")   # not "Laadin kassat…"
    expect(p.locator("#boot-retry")).to_be_visible()

    # A tap on any view keeps the reason and the retry (was: empty menu, "Tooteid ei leitud").
    for mode in ["tables", "kitchen", "pickup", "manager", "express"]:
        p.click(f'.nav-item[data-mode="{mode}"]')
        expect(root).to_contain_text("Serveriga ei saanud ühendust")
        expect(p.locator("#boot-retry")).to_be_visible()
        expect(root).not_to_contain_text("Tooteid ei leitud")
    expect(p.locator("#boot-retry")).to_be_focused()

    p.click("#boot-retry")                                     # still down: an honest answer again
    expect(root).to_contain_text("Serveriga ei saanud ühendust")
    expect(p.locator("#product-grid .product")).to_have_count(0)

    p.unroute("**/api/**")                                     # server back; no tap, no reload
    t0 = time.monotonic()
    expect(p.locator("#product-grid .product").first).to_be_visible(timeout=9000)
    assert time.monotonic() - t0 < 9
    names = sorted(p.locator("#product-grid .product .product-name").all_inner_texts())
    assert names == sorted(x["name"] for x in server.api("/api/v1/products") if not x.get("variant_of_id"))
    expect(p.locator("#net-status")).to_contain_text("Server ühendatud")
    expect(p.locator("#register-name")).not_to_have_text("Serveriga ühendus puudub")

    open_drawer(p)                                             # and it sells normally
    add(p, "Kohv")
    pay(p, "5,00")
    expect(p.locator("#change-due")).to_have_text("Tagasi 2,50 €")
    rows = sales(server)
    assert len(rows) == 1 and rows[0]["total_cents"] == 250


def test_lost_quote_comes_back_without_changing_the_basket(till, server):
    p = till
    p.goto(f"{server.base}/one/")
    p.wait_for_selector("#product-grid .product")
    open_drawer(p)
    add(p, "Kohv", 2)
    wait_quote(p)

    asked = []
    p.on("request", lambda r: asked.append(time.monotonic()) if r.url.endswith("/api/v1/sales/quote") else None)
    p.route("**/api/v1/sales/quote", lambda r: r.abort())
    add(p, "Tee")
    state = p.locator("#quote-state")
    expect(state).to_contain_text("Hinda ei saanud serverist")
    expect(p.locator("#pay-button")).to_be_disabled()
    expect(p.locator("#net-status")).to_contain_text("Ühendus puudub")
    p.wait_for_timeout(7000)                                    # outage: retries, but no hammering
    assert 2 <= len(asked) <= 5, len(asked)
    expect(state).to_contain_text("Hinda ei saanud serverist")  # no flicker to "Arvutan…" between tries
    assert sales(server) == []

    p.unroute("**/api/v1/sales/quote")                          # connection back; the cashier does nothing
    expect(state).to_have_text("Summad arvutas server.", timeout=5000)
    expect(p.locator("#pay-button")).to_be_enabled()
    expect(p.locator("#basket-count")).to_have_text("3")      # basket untouched
    expect(p.locator("#total")).to_have_text("7,00 €")         # 2 x 2,50 + 2,00, from the server
    expect(p.locator("#net-status")).to_contain_text("Server ühendatud")

    pay(p, "10,00")
    expect(p.locator("#change-due")).to_have_text("Tagasi 3,00 €")
    rows = sales(server)
    assert len(rows) == 1 and rows[0]["total_cents"] == 700


def test_browser_back_online_asks_for_the_quote_at_once(till, server):
    p = till
    p.goto(f"{server.base}/one/")
    p.wait_for_selector("#product-grid .product")
    open_drawer(p)
    p.context.set_offline(True)
    add(p, "Latte")
    expect(p.locator("#quote-state")).to_contain_text("Hinda ei saanud serverist")
    p.context.set_offline(False)                               # `online` event: no 3 s wait needed
    expect(p.locator("#quote-state")).to_have_text("Summad arvutas server.", timeout=2500)
    expect(p.locator("#basket-count")).to_have_text("1")
    pay(p, "3,80")
    expect(p.locator("#change-due")).to_have_text("Tagasi 0,00 €")
    assert len(sales(server)) == 1


def test_a_connection_lost_between_the_two_reads_of_the_menu_does_not_leave_a_dead_till(browser, server):
    """F128: the till reads its products twice; when only the second was lost it said "Laadin…" for ever."""
    ctx = browser.new_context(viewport={"width": 1024, "height": 768})
    p, errors, lost = ctx.new_page(), [], []
    p.on("pageerror", lambda e: errors.append(str(e)))

    def second(route):
        if lost:
            route.continue_()
        else:
            lost.append(route.request.url)
            route.abort()

    p.route("**/api/v1/products?register_id=*", second)
    p.goto(f"{server.base}/one/")
    expect(p.locator("#boot-retry")).to_be_visible()
    expect(p.locator("#product-grid .product").first).to_be_visible(timeout=9000)     # on its own
    expect(p.locator("#boot-retry")).to_have_count(0)
    assert lost and not errors, errors
    ctx.close()
