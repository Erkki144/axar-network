"""The company's named discounts (owner 30.12): made in the office, chosen at the till with two presses; a product that takes
none is passed by and says so. Demo price: Võileib 4,99, Kohv 2,50."""

from __future__ import annotations

import os

import httpx
import pytest
from playwright.sync_api import expect
from conftest import HEADERS
from test_bill_discount_ui import start
from test_cashier_ui import add, open_drawer, wait_quote
from test_discount_ui import table
from test_server_auth import auth_server, login, till  # noqa: F401  (fixtures)

SHOTS = os.environ.get("SHOTS")


def shot(page, name):
    if SHOTS:
        page.screenshot(path=f"{SHOTS}/{name}.png")


def make(server, name, pct, head=None, **more):
    r = httpx.post(f"{server.base}/api/v1/catalog/discounts", json={"name": name, "pct": pct, **more}, headers=head or HEADERS, timeout=20)
    assert r.status_code == 201, r.text
    return r.json()


def limit(server, name, pct):
    pid = next(p["id"] for p in server.api("/api/v1/products") if p["name"] == name)
    card = server.api(f"/api/v1/catalog/products/{pid}")
    r = httpx.put(f"{server.base}/api/v1/catalog/products/{pid}", json={"version": card["version"], "discount_max_pct": pct}, headers=HEADERS, timeout=20)
    assert r.status_code == 200, r.text
    return pid


def fits(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


@pytest.mark.parametrize("size", [(390, 844), (1366, 768)])
def test_two_presses_at_the_counter_and_what_takes_none_is_said(browser, server, size):
    make(server, "Tudeng", 10)
    make(server, "Püsiklient", 20, up_to=True, reason_code="REGULAR")
    limit(server, "Kohv", 0)
    page = start(browser, server, size)
    add(page, "Kohv")
    wait_quote(page)
    expect(page.locator("#bill-discount")).to_have_text("Soodustuseta")
    expect(page.locator("#bill-discount")).to_be_disabled()
    add(page, "Võileib")
    wait_quote(page)
    page.click("#bill-discount")
    expect(page.locator(".discount-less")).to_have_text("Soodustuseta: Kohv.")
    expect(page.locator("#discount-save")).to_have_count(0)
    shot(page, f"named-dialog{size[0]}")
    fits(page)
    page.locator(".discount-named button", has_text="Tudeng").click()                    # the second press gives it
    expect(page.locator("#modal")).to_be_hidden()
    wait_quote(page)
    expect(page.locator("#subtotal")).to_have_text("6,99 €")                              # 4,99 - 0,50 + 2,50
    expect(page.locator("#bill-discount")).to_have_text("−10 % · Tudeng")
    page.reload()
    wait_quote(page)
    expect(page.locator("#subtotal")).to_have_text("6,99 €")
    page.click("#bill-discount")
    page.locator(".discount-named button", has_text="Püsiklient").click()
    expect(page.locator(".discount-pcts button")).to_have_text(["5 %", "10 %", "15 %", "20 %"])
    page.click('[data-pct="15"]')
    expect(page.locator("#modal")).to_be_hidden()
    wait_quote(page)
    expect(page.locator("#subtotal")).to_have_text("6,74 €")                              # 4,99 - 0,75
    page.click("#pay-button")
    page.click("#confirm-payment")
    expect(page.locator("#receipt")).to_contain_text("Soodustus 15% Püsiklient")
    assert server.api("/api/v1/sales")[-1]["total_cents"] == 674
    page.click("#next-customer")
    add(page, "Võileib")
    wait_quote(page)
    expect(page.locator("#bill-discount")).to_have_text("Arve soodustus")
    page.close()


def test_a_discount_taken_out_of_use_does_not_stop_the_sale(browser, server):
    d = make(server, "Tudeng", 10)
    page = start(browser, server)
    add(page, "Võileib")
    page.click("#bill-discount")
    page.locator(".discount-named button", has_text="Tudeng").click()
    expect(page.locator("#modal")).to_be_hidden()
    wait_quote(page)
    expect(page.locator("#subtotal")).to_have_text("4,49 €")
    r = httpx.put(f"{server.base}/api/v1/catalog/discounts/{d['id']}", json={"name": "Tudeng", "pct": 10, "active": False}, headers=HEADERS, timeout=20)
    assert r.status_code == 200
    expect(page.locator("#sold-out-note")).to_contain_text("„Tudeng“ siin enam ei kehti")  # heard from the server, nothing pressed
    wait_quote(page)
    expect(page.locator("#subtotal")).to_have_text("4,99 €")
    page.click("#pay-button")
    page.click("#confirm-payment")
    expect(page.locator("#receipt")).to_contain_text("4,99")
    page.close()


def test_on_a_table_each_line_offers_what_it_takes(browser, server):
    make(server, "Tudeng", 10)
    make(server, "Pool hinda", 50)
    limit(server, "Mineraalvesi 0,5 l", 0)
    limit(server, "Päevasupp", 30)
    page = start(browser, server)
    table(page, [("Päevasupp", 1), ("Mineraalvesi 0,5 l", 1)])
    water = page.locator('#basket-items .cart-row:has-text("Mineraalvesi")')
    expect(water.locator(".discount-btn")).to_have_text("Soodustuseta")
    expect(water.locator(".discount-btn")).to_be_disabled()
    soup = page.locator('#basket-items .cart-row:has-text("Päevasupp")')
    soup.locator(".discount-btn").click()
    expect(page.locator(".discount-named button")).to_have_count(1)                        # half price is more than the soup takes
    page.click("#discount-other")
    expect(page.locator(".discount-pcts button")).to_have_text(["5 %", "10 %", "15 %", "20 %", "25 %", "30 %"])
    page.locator(".discount-named button", has_text="Tudeng").click()
    expect(page.locator("#order-message")).to_contain_text("Tudeng 10 % antud: Päevasupp")
    expect(soup.locator(".cart-discount")).to_have_text("Soodustus −10 % · Tudeng")
    shot(page, "named-table")
    # The whole bill: the soup gets its most, the water nothing.
    page.click("#bill-discount")
    page.locator(".discount-named button", has_text="Pool hinda").click()
    expect(page.locator("#order-message")).to_contain_text("Soodustuseta: Mineraalvesi 0,5 l")
    expect(soup.locator(".cart-discount")).to_have_text("Soodustus −30 % · Pool hinda")
    expect(page.locator("#bill-discount")).to_have_text("−30 % · Pool hinda")
    page.close()


def test_the_manager_stands_behind_it_when_the_office_says_so(till, auth_server):  # noqa: F811
    s = auth_server
    make(s, "Töötaja", 40, s.owner_headers, reason_code="STAFF")
    make(s, "Sõber", 5, s.owner_headers, needs_manager=True)
    login(till, "Kati", "4829")
    open_drawer(till)
    table(till, [("Päevasupp", 1)])
    till.locator('#basket-items .cart-row:has-text("Päevasupp") .discount-btn').click()
    till.locator(".discount-named button", has_text="Sõber").click()
    expect(till.locator("#discount-save")).to_be_disabled()
    till.fill("#approver-pin", "7351")
    till.click("#discount-save")
    expect(till.locator("#order-message")).to_contain_text("Sõber 5 % antud")
    till.locator('#basket-items .cart-row:has-text("Päevasupp") .discount-btn').click()
    till.locator(".discount-named button", has_text="Töötaja").click()                    # 40 %: the office lets the seller
    expect(till.locator("#order-message")).to_contain_text("Töötaja 40 % antud")


@pytest.mark.parametrize("size", [(390, 844), (1366, 768)])
def test_made_and_changed_in_the_office(browser, server, size):
    page = browser.new_page(viewport={"width": size[0], "height": size[1]})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{server.base}/office/#kontor/discounts")
    page.click("#disc-save")
    expect(page.locator("#disc-msg")).to_contain_text("Kirjuta soodustuse nimi")
    page.fill("#disc-name", "Tudeng")
    page.fill("#disc-pct", "10%")
    page.keyboard.press("Enter")                                                        # a name and a number are enough
    expect(page.locator("#discounts")).to_contain_text("„Tudeng“ 10 % on salvestatud")
    page.fill("#disc-name", "tudeng")
    page.fill("#disc-pct", "20")
    page.click("#disc-save")
    expect(page.locator("#disc-msg")).to_contain_text("on juba olemas")
    expect(page.locator("#disc-pct")).to_have_value("20")
    page.fill("#disc-name", "Kohvitund")
    page.select_option("#disc-what", "some")
    page.click("#disc-save")
    expect(page.locator("#disc-msg")).to_contain_text("Vali vähemalt üks")
    page.fill("#disc-find", "kohv")
    page.locator(".disc-picks label", has_text="Kohv").first.click()
    expect(page.locator("#disc-msg")).to_have_text("")
    shot(page, f"office-discounts{size[0]}")
    page.click("#disc-save")
    row = page.locator("[data-discount='Kohvitund']")
    expect(row).to_contain_text("20 %")
    expect(row).to_contain_text("Kohv")
    fits(page)
    row.locator("button").click()
    expect(page.locator("#disc-name")).to_have_value("Kohvitund")
    expect(page.locator(".disc-picks input").first).to_be_checked()
    page.uncheck("#disc-active")
    page.click("#disc-save")
    expect(row).to_contain_text("pole kasutusel")
    assert [x["name"] for x in server.api("/api/v1/discounts")] == ["Tudeng"]
    # What a product takes stands on its card and in the list here.
    page.goto(f"{server.base}/office/#kontor/catalog")
    page.fill("#cat-search", "Kohv")
    page.locator(".cat-open", has_text="Kohv").first.click()
    expect(page.locator("#card-discount option").first).to_have_text("Nagu rühmal: piiranguta")
    page.select_option("#card-discount", "0")
    page.click("#card-save")
    expect(page.locator("#announcer")).to_have_text("Tootekaart salvestati")
    expect(page.locator("#card-discount")).to_have_value("0")
    page.goto(f"{server.base}/office/#kontor/discounts")
    expect(page.locator("#discount-limits")).to_contain_text("soodustuseta")
    shot(page, f"office-discount-list{size[0]}")
    fits(page)
    assert errors == []
    page.close()
