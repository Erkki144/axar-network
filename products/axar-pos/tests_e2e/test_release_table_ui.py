"""F63: a table tapped by mistake is freed with one press."""

from __future__ import annotations

import httpx
from playwright.sync_api import expect

from conftest import HEADERS
from test_cashier_ui import add, open_drawer, wait_quote
from test_table_transfer_ui import card


def test_a_table_opened_by_mistake_is_freed(tablet, server):
    open_drawer(tablet)
    tablet.click('[data-mode="tables"]')
    button = tablet.locator("#table-release-button")
    expect(button).to_be_hidden()
    card(tablet, "Laud 01").click()
    expect(card(tablet, "Laud 01")).to_contain_text("Arve avatud")
    expect(button).to_be_visible()
    add(tablet, "Päevasupp")
    wait_quote(tablet)
    expect(button).to_be_hidden()                                   # goods on the bill: nothing to press
    card(tablet, "Laud 02").click()
    button.click()
    expect(tablet.locator("#order-message")).to_have_text("Laud 02 on vaba.")
    expect(card(tablet, "Laud 02")).to_contain_text("Vaba")
    expect(card(tablet, "Laud 01")).to_contain_text("1 tk")
    expect(button).to_be_hidden()
    card(tablet, "Laud 02").click()                                  # and it can be opened again
    add(tablet, "Päevasupp")
    expect(card(tablet, "Laud 02")).to_contain_text("1 tk")


def test_an_item_added_on_another_device_is_kept(tablet, server):
    open_drawer(tablet)
    tablet.click('[data-mode="tables"]')
    card(tablet, "Laud 01").click()
    button = tablet.locator("#table-release-button")
    expect(button).to_be_visible()
    soup = next(p for p in server.api("/api/v1/products") if p["name"] == "Päevasupp")

    def other_device_first(route):
        o = next(t for t in server.api("/api/v1/tables") if t["name"] == "Laud 01")["open_order"]
        r = httpx.put(f"{server.base}/api/v1/orders/{o['id']}/lines", headers=HEADERS, timeout=5,
                      json={"version": o["version"], "lines": [{"product_id": soup["id"], "quantity": 1}]})
        assert r.status_code == 200, r.text
        route.continue_()
    tablet.route("**/release", other_device_first)
    button.click()
    expect(tablet.locator("#order-message")).to_contain_text("Arvet muudeti teises seadmes")
    expect(tablet.locator("#basket-items .cart-row")).to_have_count(1)
    expect(button).to_be_hidden()


def test_a_lost_answer_still_ends_with_a_free_table(tablet, server):
    open_drawer(tablet)
    tablet.click('[data-mode="tables"]')
    card(tablet, "Laud 01").click()

    def answer_lost(route):
        route.fetch()          # the server did it
        route.abort()
    tablet.route("**/release", answer_lost)
    tablet.locator("#table-release-button").click()
    expect(tablet.locator("#order-message")).to_have_text("Laud 01: tühi arve on suletud ja laud vaba.")
    expect(card(tablet, "Laud 01")).to_contain_text("Vaba")
    expect(tablet.locator("#table-release-button")).to_be_hidden()
