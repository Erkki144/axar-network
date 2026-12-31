"""Guests at a table (owner 30.12): two presses at the till, the cook sees it, the even share starts from it; with many
tables the number and Enter open one. Phone and laptop. Päevasupp 5,90, Kohv 2,50: 14,30."""

import json
import os

import pytest
from playwright.sync_api import expect
from test_bills_of_a_table_ui import dinner
from test_cashier_ui import wait_quote
from test_table_transfer_ui import card

SHOTS = os.environ.get("SHOTS")


def choose(p, n):
    p.click("#guests-button")
    p.locator("#guests-pick").get_by_role("button", name=f"{n} külalist", exact=True).click()
    expect(p.locator("#guests-button")).to_have_text(f"Külalisi: {n}")


@pytest.mark.parametrize("who", ["phone", "laptop"])
def test_counted_once_and_used_everywhere(request, who, server):
    p = request.getfixturevalue(who)
    dinner(p)
    choose(p, 4)
    expect(p.locator("#guests-pick")).to_be_hidden()
    expect(p.locator("#subtotal")).to_have_text("14,30 €")                           # the bill stays as it was
    assert p.locator("#guests-button").bounding_box()["height"] >= 48
    p.click("#guests-button")
    boxes = [b.bounding_box() for b in p.locator("#guests-pick > *").all()]
    assert all(b["height"] >= 48 and b["width"] >= 44 for b in boxes)
    if SHOTS:
        p.locator("#guests-button").scroll_into_view_if_needed(); p.screenshot(path=f"{SHOTS}/guests_{who}.png")
    p.click("#guests-button")
    wait_quote(p)
    p.click("#split-button")
    expect(p.locator("#bill-each")).to_have_text("3,58 €")                           # 3,575 up to a whole cent
    p.click("#method-card"); p.click('[data-how="even"]')
    expect(p.locator("#people")).to_have_text("4 inimest")
    expect(p.locator("#bill-amount")).to_have_value("3,58")
    if SHOTS:
        p.screenshot(path=f"{SHOTS}/guests_even_{who}.png")
    p.click("#people-less")
    p.click('[data-how="sum"]'); p.click('[data-how="even"]')
    expect(p.locator("#people")).to_have_text("3 inimest")                           # the cashier's own number stays
    p.click("#people-more")
    for share in ("3,58", "3,58", "3,57", "3,57"):
        expect(p.locator("#bill-amount")).to_have_value(share)
        p.click("#bill-confirm")
    expect(p.locator("#receipt")).to_contain_text("14,30")
    p.click("#next-customer")
    expect(card(p, "Laud 01")).to_contain_text("Vaba")


def test_more_than_nine_a_wrong_number_and_none(laptop, server):
    dinner(laptop)
    laptop.click("#guests-button")
    laptop.fill("#guests-more", "0"); laptop.press("#guests-more", "Enter")
    expect(laptop.locator("#guests-more")).to_have_value("")
    expect(laptop.locator("#guests-button")).to_have_text("Külalisi: –")
    laptop.fill("#guests-more", "12"); laptop.press("#guests-more", "Enter")
    expect(laptop.locator("#guests-button")).to_have_text("Külalisi: 12")
    expect(card(laptop, "Laud 01")).to_contain_text("12 külalist")
    laptop.reload()
    expect(laptop.locator("#guests-button")).to_have_text("Külalisi: 12")
    laptop.click("#send-button")
    expect(laptop.locator("#send-button")).to_be_disabled()
    laptop.click('[data-mode="kitchen"]')
    expect(laptop.locator(".ticket-guests").first).to_have_text("12 külalist")
    laptop.click('[data-mode="tables"]')
    laptop.click("#guests-button")
    laptop.get_by_role("button", name="Eemalda külaliste arv").click()
    expect(laptop.locator("#guests-button")).to_have_text("Külalisi: –")


def test_a_lost_answer_and_another_till(laptop, server):
    dinner(laptop)
    laptop.route("**/guests", lambda r: (r.fetch(), r.abort()))                       # written, the answer is lost
    choose(laptop, 3)
    expect(laptop.locator("#order-message")).to_be_hidden()
    laptop.unroute("**/guests")
    laptop.route("**/guests", lambda r: r.abort())                                    # not written: it is said
    laptop.click("#guests-button")
    laptop.get_by_role("button", name="5 külalist", exact=True).click()
    expect(laptop.locator("#order-message")).to_contain_text("Külaliste arvu ei salvestatud")
    expect(laptop.locator("#guests-button")).to_have_text("Külalisi: 3")


def test_the_counter_asks_nothing(laptop):
    expect(laptop.locator("#guests-button")).to_be_hidden()


def test_many_tables_open_by_number(browser, server):
    p = browser.new_page(viewport={"width": 1366, "height": 768})

    def many(route):
        real = route.fetch().json()
        blank = {**real[-1], "open_order": None, "map_row": None, "map_col": None}
        route.fulfill(status=200, content_type="application/json", body=json.dumps(
            real + [{**blank, "id": 9000 + n, "code": f"X{n}", "name": f"Terrass {n}"} for n in range(50, 65)]))
    p.route("**/api/v1/tables", many)
    p.goto(server.base)
    p.click('[data-mode="tables"]')
    nr = p.locator("#table-nr")
    nr.fill("99"); nr.press("Enter")
    expect(p.locator("#table-jump")).to_contain_text("Sellist lauda pole")
    nr.fill("1"); nr.press("Enter")                                                    # „Laud 01“ and „Terrass 01“: which?
    if SHOTS:
        p.screenshot(path=f"{SHOTS}/table_jump.png")
    p.locator("#table-jump").get_by_role("button", name="Laud 01").click()
    expect(p.locator("#basket-title")).to_have_text("Laud 01 · arve")
    expect(nr).to_have_value("")
    nr.fill("terrass 02"); nr.press("Enter")                                           # only one: straight there
    expect(p.locator("#basket-title")).to_have_text("Terrass 02 · arve")
    p.unroute_all(behavior="wait")      # a refresh still inside ``many`` would fail in the next test (#429 CI, 30.12)
    p.close()
