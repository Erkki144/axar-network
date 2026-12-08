"""Owner 08.12 ("käigud"): the soup goes now, the sandwich waits until the waiter calls course 2."""

from __future__ import annotations

from playwright.sync_api import expect

from test_cashier_ui import add, open_drawer, wait_quote


def test_a_held_course_waits_until_the_waiter_calls_it(phone, server):
    open_drawer(phone)
    phone.click('[data-mode="tables"]')
    phone.locator("#table-grid .table-card", has_text="Laud 01").click()
    add(phone, "Päevasupp"); add(phone, "Võileib"); wait_quote(phone)
    chip = phone.locator('.cart-row:has-text("Võileib") .course-btn')
    expect(chip).to_have_text("▶ Kohe")
    chip.click()
    expect(chip).to_have_text("⏸ Käik 2")
    expect(phone.locator('.cart-row:has-text("Võileib") .cart-detail')).to_contain_text("ootab käiku 2")
    expect(phone.locator("#fire-course-button")).to_have_text("Saada käik 2 (1) ↗")
    expect(phone.locator("#send-button")).to_contain_text("(1)")                     # only the soup
    phone.click("#send-button")
    expect(phone.locator("#send-button")).to_contain_text("Kohe-tooted saadetud")
    tickets = server.api("/api/v1/kitchen/tickets")
    assert [(ln["name"], ln["course"]) for t in tickets for ln in t["lines"]] == [("Päevasupp", None)]
    expect(phone.locator('.cart-row:has-text("Päevasupp") .course-btn')).to_be_disabled()   # sent: fixed
    phone.click("#fire-course-button")
    expect(phone.locator("#fire-course-button")).to_be_hidden()
    expect(phone.locator("#send-button")).to_contain_text("Kõik tooted kööki saadetud")
    lines = [ln for t in server.api("/api/v1/kitchen/tickets") for ln in t["lines"]]
    assert sorted((ln["name"], ln["course"] or 0) for ln in lines) == [("Päevasupp", 0), ("Võileib", 2)]
    phone.click('[data-mode="kitchen"]')
    expect(phone.locator("#kds-grid .course-tag")).to_have_text("K2")


def test_paying_sends_a_course_that_is_still_held(phone, server):
    open_drawer(phone)
    phone.click('[data-mode="tables"]')
    phone.locator("#table-grid .table-card", has_text="Laud 02").click()
    add(phone, "Võileib"); wait_quote(phone)
    phone.locator('.cart-row:has-text("Võileib") .course-btn').click()
    expect(phone.locator("#fire-course-button")).to_be_visible()
    wait_quote(phone)
    phone.click("#pay-button")
    expect(phone.locator("#fire-course-button")).to_be_hidden()
    assert [ln["course"] for t in server.api("/api/v1/kitchen/tickets") for ln in t["lines"]] == [2]
