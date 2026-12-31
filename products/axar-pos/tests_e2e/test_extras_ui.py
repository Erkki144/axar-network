"""Paid extras (owner 29.12) the whole way: said in the office, approved by another person, added on the line of the
dish at the till, read by the cook, paid, and given back. Demo price: Võileib 4,99; Juust 0,70 and
Peekon 1,20 are made here. Every sum is written out."""

from __future__ import annotations

import uuid

import httpx
import pytest
from playwright.sync_api import expect
from test_cashier_ui import add, open_drawer, wait_quote

SECOND = {"X-Tenant-ID": "demo", "X-Cashier-ID": "mari", "X-Role": "manager"}


def second(srv, method, path, body=None):
    r = httpx.request(method, f"{srv.base}{path}", json=body, headers={**SECOND, "Idempotency-Key": str(uuid.uuid4())}, timeout=5)
    assert r.status_code in (200, 201), r.text
    return r.json()


def approve_all(srv):
    for x in second(srv, "GET", "/api/v1/pricing/prices/pending"):
        second(srv, "POST", f"/api/v1/pricing/prices/{x['id']}/approve", {})


def dish(srv, name):
    return next(p for p in srv.api("/api/v1/products") if p["name"] == name)


@pytest.fixture
def offered(server):
    """Võileib with Juust 0,70 and Peekon 1,20: said by one person, approved by another."""
    pid = dish(server, "Võileib")["id"]
    for name, cents in (("Juust", 70), ("Peekon", 120)):
        r = httpx.post(f"{server.base}/api/v1/catalog/products/{pid}/extras", json={"name": name, "price_cents": cents},
                       headers={**SECOND, "X-Cashier-ID": "jaan"}, timeout=5)
        assert r.status_code == 201, r.text
    approve_all(server)
    return pid


def row(page, n=0):
    return page.locator('#basket-items .cart-row:has-text("Võileib")').nth(n)


def choose(page, names, button="#extras-save", n=0):
    row(page, n).locator(".extra-btn").click()
    for x in names:
        page.locator(f'.extra-row[data-extra="{x}"] .variant-option').click()
    page.click(button)


def fits(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_the_office_offers_extras_and_takes_them_away(browser, server):
    warm = second(server, "POST", "/api/v1/catalog/groups", {"name": "Soojad"})["id"]
    for name in ("Võileib", "Päevasupp"):
        card = second(server, "GET", f"/api/v1/catalog/products/{dish(server, name)['id']}")
        second(server, "PUT", f"/api/v1/catalog/products/{card['id']}", {"version": card["version"], "group_id": warm})
    ctx = browser.new_context(viewport={"width": 1366, "height": 768}); p = ctx.new_page()
    errors = []; p.on("pageerror", lambda e: errors.append(str(e))); p.on("dialog", lambda d: d.accept())
    p.goto(f"{server.base}/office/")
    p.click("#office-tab-catalog")
    p.fill("#cat-search", "Võileib")
    p.locator(".cat-open", has_text="Võileib").first.click()
    box = p.locator("#cat-extras")
    expect(box).to_contain_text("Lisandeid pole.")
    p.fill("#card-short", "Leib")                                                  # typed and not saved yet
    p.click("#extra-add")
    expect(p.locator("#extra-msg")).to_contain_text("Sisesta lisandi nimi")
    p.fill("#extra-name", "Juust"); p.fill("#extra-price", "0,70"); p.keyboard.press("Enter")
    expect(box).to_contain_text("Lisand „Juust“ lisatud. Hind 0,70 €")
    expect(box.locator('[data-extra="Juust"]')).to_contain_text("hind ootab kinnitust")
    expect(p.locator("#card-short")).to_have_value("Leib")
    expect(p.locator("#extra-name")).to_be_focused()
    p.fill("#extra-name", "juust"); p.click("#extra-add")                          # the same again: still one
    expect(box).to_contain_text("Lisand „Juust“ lisatud.")
    expect(box.locator(".extra-admin-list li")).to_have_count(1)
    approve_all(server)
    bread = dish(server, "Võileib")
    assert len(bread["extras"]) == 1
    # A whole group: its own product shows it as well, with where it comes from.
    p.fill("#extra-name", "Leivaviil"); p.fill("#extra-price", "0,30"); p.select_option("#extra-where", index=1); p.click("#extra-add")
    expect(box.locator('[data-extra="Leivaviil"]')).to_contain_text("rühm „Soojad“")
    approve_all(server)
    assert {x["name"]: len(x["extras"]) for x in server.api("/api/v1/products") if x["extras"]} == {"Võileib": 2, "Päevasupp": 1}
    box.locator('[data-extra="Leivaviil"] .extra-remove').click()
    expect(box.locator('[data-extra="Leivaviil"]')).to_have_count(0)
    assert [x["name"] for x in server.api("/api/v1/products") if x["extras"]] == ["Võileib"]
    box.locator(".extra-open").click()                                             # the extra's own card
    expect(p.locator("#cat-card")).to_contain_text("· lisand")
    expect(p.locator('#cat-extras [data-extra="Võileib"]')).to_be_visible()
    p.click("#card-back")
    p.fill("#cat-search", "Juust")
    expect(p.locator("#cat-product-list tr", has_text="Juust")).to_contain_text("lisand")
    fits(p)
    assert errors == [], errors
    ctx.close()


@pytest.mark.parametrize("size", ["phone", "tablet"])
def test_a_counter_sale_with_extras_from_the_tap_to_the_cook_and_back(size, server, offered, request):
    page = request.getfixturevalue(size)
    open_drawer(page)
    expect(page.locator('#product-grid .product[data-name="juust"]')).to_have_count(0)      # no button of its own
    add(page, "Võileib", 2)
    choose(page, ["Juust", "Peekon", "Juust"], "#extras-one")                       # one with, one without
    expect(page.locator('#basket-items .cart-row:has-text("Võileib")')).to_have_count(2)
    wait_quote(page)
    rich = page.locator('#basket-items .cart-row:has(.cart-extra)')
    expect(rich.locator(".cart-extra")).to_have_text(["+ 2 × Juust · 0,70 € / tk", "+ Peekon · 1,20 €"])
    expect(rich.locator(".cart-price")).to_have_text("7,59 €")                      # 4,99 + 0,70 + 0,70 + 1,20
    add(page, "Võileib")                                                            # a tap adds to the plain one
    expect(rich.locator(".qty-count")).to_have_text("1")
    rich.locator('[aria-label^="Lisa:"]').click()
    wait_quote(page)
    expect(rich.locator(".cart-price")).to_have_text("15,18 €")
    expect(page.locator("#subtotal")).to_have_text("25,16 €")                       # 2 × 4,99 + 15,18
    page.reload(); wait_quote(page)
    expect(page.locator("#subtotal")).to_have_text("25,16 €")                       # the tab keeps them
    fits(page)
    page.click("#pay-button"); page.fill("#tender-input", "30,00"); page.click("#confirm-payment")
    expect(page.locator("#order-number")).to_be_visible()
    [sale] = server.api("/api/v1/sales")
    assert [(x["name"], x["quantity"], x["gross_cents"], x["extra_of"]) for x in sale["lines"]] == [
        ("Võileib", 2, 998, None), ("Võileib", 2, 998, None), ("Juust", 4, 280, 2), ("Peekon", 2, 240, 2)]
    page.click("#next-customer")
    page.click('[data-mode="kitchen"]')
    expect(page.locator("#kds-grid .ticket-extra")).to_have_text("+ 2 × Juust, + Peekon")
    # One of the two with extras comes back: its extras come with it.
    page.click('[data-mode="manager"]')
    page.locator('button:has-text("Tagasta")').first.click()
    page.locator('button[data-line="2"]').click()
    expect(page.locator('.refund-line:has-text("+ Juust") .qty-count')).to_have_text("2")
    expect(page.locator('.refund-line:has-text("+ Peekon") .qty-count')).to_have_text("1")


def test_a_table_bill_with_extras_split_sent_and_sold_out(tablet, server, offered):
    page = tablet
    open_drawer(page)
    page.click('[data-mode="tables"]')
    page.locator("#table-grid .table-card", has_text="Laud 01").click()
    add(page, "Võileib", 2)
    expect(row(page).locator(".qty-count")).to_have_text("2")
    choose(page, ["Juust"])
    expect(row(page).locator(".cart-extra")).to_have_text("+ Juust · 0,70 €")
    choose(page, ["Juust"], "#extras-one")                                          # one of them with double cheese
    expect(page.locator("#basket-items .cart-row")).to_have_count(2)
    wait_quote(page)
    expect(page.locator("#subtotal")).to_have_text("12,08 €")                       # 2 × 4,99 + 3 × 0,70
    page.click("#send-button")
    expect(page.locator("#send-button")).to_contain_text("kööki saadetud")
    expect(row(page).locator(".extra-btn")).to_be_disabled()
    [ticket] = server.api("/api/v1/kitchen/tickets")
    assert sorted(x["extras"] for x in ticket["lines"]) == ["+ 2 × Juust", "+ Juust"]
    # „Märgi otsas“ shows the extras, and a sold-out one is not added any more.
    page.click("#sold-out-mode") if page.locator("#sold-out-mode").is_visible() else None
    page.locator('#product-grid .product[data-name="peekon"]').click()
    expect(page.locator('#product-grid .product[data-name="peekon"]')).to_contain_text("OTSAS")
    page.click("#sold-out-mode")
    add(page, "Võileib")
    fresh = page.locator("#basket-items .cart-row:not(:has(.cart-extra))")
    fresh.locator(".extra-btn").click()
    expect(page.locator('.extra-row[data-extra="Peekon"] .variant-option')).to_be_disabled()
    expect(page.locator('.extra-row[data-extra="Peekon"]')).to_contain_text("OTSAS")
    page.keyboard.press("Escape")
