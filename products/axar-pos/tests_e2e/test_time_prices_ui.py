"""A price by the hour (owner 30.12, docs/AJAHINNAD_K7.md). OFFICE: on the product's card, weekdays and lunch already
chosen, another person approves. TILL: changes the price by itself, says until when, and never takes money for an old sum.
Demo: Päevasupp 5,90, Kohv 2,50. The browser's server has the real clock, so windows are set around now."""

import os
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
from playwright.sync_api import expect
from test_bill_discount_ui import start
from test_cashier_ui import add, wait_quote
from test_extras_ui import dish, fits, second

SHOTS = os.environ.get("SHOTS")
FIRST = {"X-Tenant-ID": "demo", "X-Cashier-ID": "jaan", "X-Role": "manager"}


def shot(p, name, **kw):
    if SHOTS:
        p.screenshot(path=f"{SHOTS}/{name}.png", **kw)


def now():
    return datetime.now(ZoneInfo("Europe/Tallinn"))


def m(t):
    return t.hour * 60 + t.minute


def make(srv, name="Päevasupp", cents=490, start_at=None, end_at=None, approve=True):
    """Holds from a minute ago for three hours unless said otherwise; every day, so midnight does not matter."""
    a, b = start_at or now() - timedelta(minutes=1), end_at or now() + timedelta(hours=3)
    r = httpx.post(f"{srv.base}/api/v1/pricing/products/{dish(srv, name)['id']}/time-prices", headers=FIRST, timeout=5,
                   json={"price_cents": cents, "days": 127, "from_minute": m(a), "to_minute": m(b)})
    assert r.status_code == 201, r.text
    if approve:
        second(srv, "POST", f"/api/v1/pricing/time-prices/{r.json()['id']}/approve", {})
    return r.json()["id"]


def tile(p, name):
    return p.locator("#product-grid .product", has_text=name).first


def open_card(p, srv, name):
    p.goto(f"{srv.base}/office/")
    p.wait_for_selector("#office-menu [aria-current]", state="attached")
    p.evaluate("document.querySelector('#office-tab-catalog').click()")
    p.locator(".cat-open", has_text=name).first.click()
    expect(p.locator("#time-prices")).to_contain_text("Hind kellaaja järgi")


# ------------------------------------------------------------------ OFFICE


@pytest.mark.parametrize("size", [(390, 844), (820, 1180), (1366, 650)])
def test_one_price_and_one_press_then_another_person(browser, server, size):
    p = browser.new_page(viewport={"width": size[0], "height": size[1]})
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.on("dialog", lambda d: d.accept())
    open_card(p, server, "Päevasupp")
    p.click("#time-add")
    expect(p.locator("#time-price")).to_be_focused()
    p.keyboard.type("4,90")                                              # the only thing to write: weekdays 11-14 stand there
    expect(p.locator("#time-sum")).to_have_text("Tavaline hind 5,90 €. E–R 11.00–14.00 maksab 4,90 €.")
    p.locator("#time-form").scroll_into_view_if_needed()
    shot(p, f"time_form_{size[0]}")
    fits(p)
    for b in p.locator("#time-form button, #time-form input, #time-form select").all():
        if b.is_visible():
            assert b.bounding_box()["height"] >= 40, b.get_attribute("id")
    p.dblclick("#time-save")
    expect(p.locator("#time-msg")).to_contain_text("ootab teise inimese kinnitust")
    [v] = second(server, "GET", "/api/v1/pricing/time-prices")          # a hasty hand sent one
    assert (v["price_cents"], v["days"], v["from_minute"], v["to_minute"], v["status"]) == (490, 31, 660, 840, "draft")
    expect(p.locator("#time-prices [data-time-price]")).to_contain_text("ootab kinnitust, esitas sina")
    expect(p.locator("#time-prices").get_by_text("Kinnita", exact=True)).to_have_count(0)
    second(server, "POST", f"/api/v1/pricing/time-prices/{v['id']}/approve", {})
    open_card(p, server, "Päevasupp")
    p.locator("#time-prices").get_by_text("Muuda", exact=True).click()
    expect(p.locator("#time-price")).to_have_value("4,90")
    p.fill("#time-price", "6,50")
    expect(p.locator("#time-sum")).to_contain_text("NB! See on tavalisest hinnast kallim.")
    p.click("#time-cancel")
    p.locator("#time-prices").scroll_into_view_if_needed()
    shot(p, f"time_card_{size[0]}")
    p.locator("#time-prices").get_by_text("Lõpeta", exact=True).click()
    expect(p.locator("#time-msg")).to_contain_text("Ajahind on lõpetatud")
    assert second(server, "GET", "/api/v1/pricing/time-prices") == [] and errors == []


def test_the_second_person_approves_it_beside_the_other_prices(browser, server):
    tid = make(server, approve=False)
    p = browser.new_page(viewport={"width": 1366, "height": 768})
    p.goto(f"{server.base}/office/")
    p.wait_for_selector("#office-menu [aria-current]", state="attached")
    p.evaluate("document.querySelector('#office-tab-catalog').click()")
    row = p.locator(f"#time-pending [data-time-price='{tid}']")
    expect(row).to_contain_text("Päevasupp")
    expect(row).to_contain_text("muidu 5,90 €")
    shot(p, "time_pending")
    row.get_by_text("Kinnita", exact=True).click()
    expect(p.locator("#time-pending")).to_contain_text("on kinnitatud. Kassad vahetavad hinda ise")
    assert dish(server, "Päevasupp")["price_cents"] == 490


def test_an_overlap_is_said_in_words(browser, server):
    make(server, start_at=now().replace(hour=11, minute=0), end_at=now().replace(hour=14, minute=0))
    p = browser.new_page(viewport={"width": 1366, "height": 768})
    open_card(p, server, "Päevasupp")
    p.click("#time-add")
    p.fill("#time-price", "4,50")
    p.press("#time-price", "Enter")
    expect(p.locator("#time-form .pay-state")).to_contain_text("Samal ajal kehtib juba teine ajahind: 4,90 €, iga päev 11.00–14.00.")
    expect(p.locator("#time-price")).to_have_value("4,50")


# ------------------------------------------------------------------ TILL


@pytest.mark.parametrize("size", [(390, 844), (1024, 768), (1366, 768)])
def test_the_till_shows_it_sells_it_and_adds_no_discount(browser, server, size):
    make(server)
    until = dish(server, "Päevasupp")["price_until"]
    p = start(browser, server, size)
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    expect(tile(p, "Päevasupp").locator(".product-price")).to_have_text(f"4,90 € kuni {until}")
    shot(p, f"time_till_{size[0]}")
    fits(p)
    add(p, "Päevasupp")
    wait_quote(p)
    expect(p.locator("#subtotal")).to_have_text("4,90 €")
    expect(p.locator("#basket-items .cart-detail").first).to_have_text("ajahind")
    expect(p.locator("#basket-items .cart-price").first).to_have_text("4,90 €")
    expect(p.locator("#bill-discount")).to_have_text("Soodustuseta")
    p.evaluate("document.querySelector('#pay-button').click()")
    p.click("#confirm-payment")
    expect(p.locator("#receipt")).to_contain_text("KOKKU")
    assert errors == []


@pytest.mark.parametrize("how", ["cash", "card"])
def test_an_old_sum_on_the_screen_takes_no_money(browser, server, how):
    """The till has lost its live stream; the price ends while the payment is open."""
    tid = make(server)
    p = start(browser, server)
    p.route("**/api/v1/events/**", lambda r: r.abort())
    p.reload()
    add(p, "Päevasupp")
    wait_quote(p)
    p.evaluate(f"document.querySelector('{'#pay-button' if how == 'cash' else '#card-button'}').click()")
    button = p.locator("#confirm-payment" if how == "cash" else "#bill-confirm")
    expect(button).to_be_enabled()
    second(server, "POST", f"/api/v1/pricing/time-prices/{tid}/end", {})
    button.click()
    expect(p.locator("#modal")).to_contain_text("Uus summa on 5,90 €, enne oli 4,90 €")
    shot(p, f"time_moved_{how}")
    assert server.api("/api/v1/sales") == []
    button.click()
    expect(p.locator("#receipt")).to_contain_text("5,90")
    [sale] = server.api("/api/v1/sales")
    assert sale["total_cents"] == 590


def test_the_till_changes_the_price_itself_at_the_minute(browser, server):
    """No press, no live event: the clock alone. A basket is told about the new sum."""
    end = (now() + timedelta(seconds=75 if now().second > 45 else 60)).replace(second=0, microsecond=0)
    make(server, end_at=end)
    p = start(browser, server)
    p.route("**/api/v1/events/**", lambda r: r.abort())
    p.reload()
    add(p, "Päevasupp")
    wait_quote(p)
    expect(p.locator("#subtotal")).to_have_text("4,90 €")
    expect(p.locator("#subtotal")).to_have_text("5,90 €", timeout=80_000)
    assert 0 <= time.time() - end.timestamp() < 15
    expect(p.locator("#sold-out-note")).to_have_text("Hind muutus kellaajaga: Päevasupp 5,90 €. Ütle kliendile uus summa.")
    expect(tile(p, "Päevasupp").locator(".product-price")).to_have_text("5,90 €")


def test_a_table_keeps_what_it_ordered_and_a_new_one_costs_the_price_of_now(browser, server):
    tid = make(server)
    p = start(browser, server)
    p.get_by_role("button", name="Lauad").click()
    p.locator(".table-card").first.click()
    add(p, "Päevasupp")
    wait_quote(p)
    expect(p.locator("#subtotal")).to_have_text("4,90 €")
    second(server, "POST", f"/api/v1/pricing/time-prices/{tid}/end", {})
    expect(tile(p, "Päevasupp").locator(".product-price")).to_have_text("5,90 €")
    expect(p.locator("#subtotal")).to_have_text("4,90 €")
    p.locator("#basket-items .cart-row").first.get_by_role("button", name="Lisa").first.click()
    expect(p.locator("#basket-items .cart-row")).to_have_count(2)
    wait_quote(p)
    expect(p.locator("#subtotal")).to_have_text("10,80 €")
    shot(p, "time_table")
    assert sorted(p.locator("#basket-items .cart-price").all_inner_texts()) == ["4,90 €", "5,90 €"]
