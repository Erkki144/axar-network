"""Owner 08.12 ("käigud"): the soup goes now, the sandwich waits until the waiter calls course 2."""

from __future__ import annotations

import httpx
from playwright.sync_api import expect

from conftest import HEADERS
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


def test_the_office_says_it_once_and_the_waiter_presses_nothing(browser, server):
    """30.12, as Odoo sorts a bill by itself: the sandwich waits, one press sends it at once after all."""
    from conftest import _page
    ctx = browser.new_context(viewport={"width": 1366, "height": 768})
    o = ctx.new_page()
    o.goto(f"{server.base}/office/")
    o.click("#office-tab-catalog")
    o.locator("#group-new summary").click()
    o.fill("#group-name", "Pearoad")
    expect(o.locator("#group-course option:checked")).to_have_text("Kohe")
    o.select_option("#group-course", "2")
    o.click("#group-submit")
    expect(o.locator("#office-body")).to_contain_text("Pearoad")
    gid = next(g["id"] for g in server.api("/api/v1/catalog/groups") if g["name"] == "Pearoad")
    pid = next(p["id"] for p in server.api("/api/v1/products") if p["name"] == "Võileib")
    httpx.post(f"{server.base}/api/v1/catalog/products/regroup", headers=HEADERS,
               json={"product_ids": [pid], "group_id": gid}).raise_for_status()
    o.reload()
    o.locator("#office-body").get_by_role("button", name="Pearoad").first.click()
    expect(o.locator("#group-gives")).to_contain_text("Laua arvel ootab: 2. käik.")
    ctx.close()

    p = _page(browser, server, 390, 844)
    open_drawer(p)
    add(p, "Võileib"); wait_quote(p)
    expect(p.locator(".cart-row .cart-detail")).not_to_contain_text("ootab")          # the counter has no courses
    p.click('[data-mode="tables"]')
    p.locator("#table-grid .table-card", has_text="Laud 03").click()
    add(p, "Võileib"); wait_quote(p)
    chip = p.locator('.cart-row:has-text("Võileib") .course-btn')
    expect(chip).to_have_text("⏸ Käik 2")
    expect(p.locator("#send-button")).to_have_text("Kohe ei lähe midagi")             # nothing was sent, so nothing says it was
    add(p, "Võileib")
    expect(p.locator('.cart-row:has-text("Võileib") .qty-count')).to_have_text("2")   # the second one joins the first
    add(p, "Päevasupp"); wait_quote(p)
    p.click("#send-button")
    assert [ln["name"] for t in server.api("/api/v1/kitchen/tickets") for ln in t["lines"]] == ["Päevasupp"]
    expect(p.locator("#fire-course-button")).to_have_text("Saada käik 2 (2) ↗")
    chip.click()
    expect(chip).to_have_text("▶ Kohe")
    p.click("#send-button")
    expect(p.locator("#send-button")).to_contain_text("Kõik tooted kööki saadetud")
    assert p.errors == []
    p.context.close()
