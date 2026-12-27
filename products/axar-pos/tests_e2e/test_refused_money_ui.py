"""F83: an answer that proves "nothing was recorded" must not lock the till.

Another till changes or pays the bill in the moment between this till's look and its payment. The till
used to call the refusal "result unknown" and stayed locked: repeating the same request can never succeed."""

import uuid

import httpx
import pytest
from playwright.sync_api import expect

from conftest import HEADERS
from test_bill_payments_ui import PENDING, table_with, tender
from test_cashier_ui import open_drawer, sales


def _send(server, method, path, body, **headers):
    r = httpx.request(method, server.base + path, headers={**HEADERS, **headers}, json=body, timeout=5)
    assert r.status_code < 300, r.text


def _another_till(server, order_id, what):
    order = server.api(f"/api/v1/orders/{order_id}")
    if what == "adds coffee":
        lines = [{"product_id": x["product_id"], "quantity": x["quantity"] + 1} for x in order["lines"]]
        _send(server, "PUT", f"/api/v1/orders/{order_id}/lines", {"version": order["version"], "lines": lines})
    else:
        reg = server.api("/api/v1/registers")[0]["id"]
        _send(server, "POST", f"/api/v1/orders/{order_id}/payments", {
            "method": "cash", "register_id": reg, "expected_total_cents": 500, "amount_cents": 500,
            "tendered_cents": 500}, **{"Idempotency-Key": str(uuid.uuid4())})


@pytest.mark.parametrize("what", ["adds coffee", "pays"])
def test_a_bill_touched_at_another_till_does_not_lock_this_one(phone, server, what):
    open_drawer(phone)
    table_with(phone, "Laud 01", "Kohv", 2)
    phone.click("#split-button")
    expect(phone.locator("#bill-total")).to_have_text("5,00 €")
    answers = []

    def just_before(route):
        _another_till(server, route.request.url.split("/")[-2], what)
        got = route.fetch()
        answers.append((got.status, got.json()["error"]))
        route.fulfill(response=got)

    phone.route("**/api/v1/orders/*/payments", just_before, times=1)
    tender(phone, "cash", "5,00")
    expect(phone.get_by_text({"adds coffee": "arvet muudeti teises seadmes",
                              "pays": "arve on tasutud (teises seadmes"}[what]).first).to_be_visible()
    assert answers == [(409, {"adds coffee": "bill_changed", "pays": "bill_closed"}[what])]
    assert phone.evaluate(f"localStorage.getItem('{PENDING}')") is None      # nothing left to recover
    if what == "adds coffee":
        expect(phone.locator("#bill-total")).to_have_text("7,50 €")          # the bill as it is now
        tender(phone, "cash", "7,50")
        expect(phone.locator("#receipt")).to_contain_text("7,50")
    phone.reload()
    expect(phone.locator("#product-grid")).to_be_visible()                   # not the recovery window
    assert [s["total_cents"] for s in sales(server)] == [{"adds coffee": 750, "pays": 500}[what]]


def test_the_reason_of_a_refused_payment_stays_while_the_fresh_bill_is_on_its_way(phone, server):
    """F126: the page waited for the fresh bill with the pay button open and no reason. A live update drew the new
    total meanwhile: the cashier saw a bill as if nothing had been pressed, and a press then was overwritten."""
    open_drawer(phone)
    table_with(phone, "Laud 01", "Kohv", 2)
    phone.click("#split-button")
    expect(phone.locator("#bill-total")).to_have_text("5,00 €")
    held, paid = [], []

    def slow(route):                                                         # only the first one after the refusal
        held.append(route) if paid and not held else route.continue_()

    def just_before(route):
        paid.append(route.request.headers["idempotency-key"])
        if len(paid) == 1:
            _another_till(server, route.request.url.split("/")[-2], "adds coffee")
        route.continue_()

    phone.route("**/api/v1/orders/*/bill", slow)
    phone.route("**/api/v1/orders/*/payments", just_before)
    tender(phone, "cash", "5,00")
    expect(phone.locator("#bill-total")).to_have_text("7,50 €")              # drawn by the live update
    reason = phone.get_by_text("arvet muudeti teises seadmes").first
    expect(reason).to_be_visible()
    assert held
    tender(phone, "cash", "5,00")                                            # part of the new total, before the late answer
    expect(phone.locator("#bill-remaining")).to_have_text("2,50 €")
    held[0].fallback()
    phone.wait_for_timeout(500)
    expect(reason).to_have_count(0)                                          # the old refusal does not come back
    assert len(set(paid)) == 2
    tender(phone, "cash", "2,50")
    expect(phone.locator("#receipt")).to_contain_text("7,50")
    assert [s["total_cents"] for s in sales(server)] == [750]
