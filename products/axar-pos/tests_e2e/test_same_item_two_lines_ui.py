"""ROADMAP_ONE 1.4, part 2: "üks supp gluteenivaba, teine tavaline" is two lines on the till.

A tap on the menu adds a plain one; a line with a note grows only by its own "+". "Ainult ühele" gives the
note to one of several. From there each line has its own kitchen note, course, discount, void and split.
Prices of the demo menu: Päevasupp 5,90, Võileib 4,99.
"""

from __future__ import annotations

import httpx
import pytest
from playwright.sync_api import expect

from conftest import HEADERS, Server
from test_cashier_ui import add, no_horizontal_scroll, open_drawer, wait_quote
from test_line_notes_ui import note
from test_server_auth import auth_server, login, till  # noqa: F401  (fixtures)


@pytest.fixture
def server(tmp_path):
    """The live event stream needs the event worker (another device's changes reach this one)."""
    srv = Server(tmp_path, {"AXAR_POS_INPROCESS_WORKER": "1"})
    yield srv
    srv.stop()


SOUP = "Päevasupp"
FREE = "gluteenivaba"


def rows(page):
    """[(quantity, note or '')] of the soup lines, top to bottom."""
    return page.locator(f'#basket-items .cart-row:has-text("{SOUP}")').evaluate_all(
        "rs => rs.map(r => [+r.querySelector('.qty-count').textContent,"
        " (r.querySelector('.cart-note')?.textContent || '').replace('↳ ', '')])")


def expect_rows(page, want):
    page.wait_for_function(
        """([name, want]) => JSON.stringify([...document.querySelectorAll('#basket-items .cart-row')]
             .filter(r => r.textContent.includes(name))
             .map(r => [+r.querySelector('.qty-count').textContent, (r.querySelector('.cart-note')?.textContent || '').replace('↳ ', '')]))
             === JSON.stringify(want)""", arg=[SOUP, want], timeout=8000)


def noted(page, text=FREE):
    return page.locator("#basket-items .cart-row", has=page.locator(".cart-note", has_text=text))


def plain(page):
    return page.locator(f'#basket-items .cart-row:has-text("{SOUP}")', has_not=page.locator(".cart-note"))


def one_note(page, row, chip=FREE):
    row.locator(".note-btn").click()
    page.locator(".note-chips button", has_text=chip).click()
    page.click("#note-one")
    expect(page.locator("#modal")).to_be_hidden()


def open_table(page, name="Laud 01"):
    page.click('[data-mode="tables"]')
    page.locator("#table-grid .table-card", has_text=name).click()
    expect(page.locator("#basket-title")).to_contain_text(f"{name} · arve")


def bill(server, name="Laud 01"):
    o = next(t["open_order"] for t in server.api("/api/v1/tables") if t["name"] == name)
    return server.api(f"/api/v1/orders/{o['id']}")


def state(server, name="Laud 01"):
    return sorted((ln["quantity"], ln["sent_quantity"], ln["note"] or "") for ln in bill(server, name)["lines"])


def test_counter_one_with_a_note_and_one_plain(phone, server):
    p = phone
    open_drawer(p)
    add(p, SOUP)
    note(p, SOUP, chip=FREE)
    add(p, SOUP)                                              # the menu always adds a plain one
    expect_rows(p, [[1, FREE], [1, ""]])
    noted(p).get_by_label(f"Lisa: {SOUP} ({FREE})").click()    # its own + grows the line with the note
    expect_rows(p, [[2, FREE], [1, ""]])
    wait_quote(p)
    expect(noted(p).locator(".cart-price")).to_have_text("11,80 €")
    expect(plain(p).locator(".cart-price")).to_have_text("5,90 €")
    no_horizontal_scroll(p)

    p.reload()                                                # both lines survive a reload of the page
    p.wait_for_selector("#product-grid .product")
    expect_rows(p, [[2, FREE], [1, ""]])
    wait_quote(p)
    expect(p.locator("#total")).to_have_text("17,70 €")
    p.click("#pay-button"); p.fill("#tender-input", "20,00"); p.click("#confirm-payment")
    expect(p.locator("#order-number")).to_be_visible()
    s = server.api("/api/v1/sales")
    assert len(s) == 1 and s[0]["total_cents"] == 1770
    assert [(ln["quantity"], ln["gross_cents"]) for ln in s[0]["lines"]] == [(2, 1180), (1, 590)]
    t = server.api("/api/v1/kitchen/tickets")
    assert [(ln["quantity"], ln["note"]) for ln in t[0]["lines"]] == [(2, FREE), (1, None)]
    p.click("#next-customer")
    expect(p.locator("#basket-count")).to_have_text("0")


def test_the_note_for_one_of_three_and_back_again(tablet, server):
    p = tablet
    open_drawer(p)
    add(p, SOUP, 3)
    one_note(p, plain(p))
    expect_rows(p, [[2, ""], [1, FREE]])
    noted(p).locator(".note-btn").click()
    expect(p.locator("#note-one")).to_be_hidden()               # nothing to divide
    p.click("#note-clear")
    expect_rows(p, [[3, ""]])                                   # they say the same again: one line
    note(p, SOUP, chip=FREE)                                    # the main button still means all of them
    expect_rows(p, [[3, FREE]])
    wait_quote(p)
    expect(p.locator("#total")).to_have_text("17,70 €")


def test_a_card_payment_begun_twice_keeps_both_lines(phone, server):
    """The hidden counter bill still has the lines of the first try; the second must neither fail nor double."""
    p = phone
    open_drawer(p)
    add(p, SOUP, 2)
    one_note(p, plain(p))
    wait_quote(p)
    p.click("#card-button")
    expect(p.locator("#bill-remaining")).to_have_text("11,80 €")
    p.click("#close-modal")
    add(p, SOUP)                                                # one more, and one more kind
    add(p, "Võileib")
    noted(p).get_by_label("Vähenda").click()
    one_note(p, plain(p), chip="kaste eraldi")
    expect_rows(p, [[1, ""], [1, "kaste eraldi"]])
    wait_quote(p)
    p.click("#card-button")
    expect(p.locator("#bill-remaining")).to_have_text("16,79 €")
    p.click("#bill-confirm")
    expect(p.locator("#receipt")).to_contain_text("16,79")
    s = server.api("/api/v1/sales")
    assert len(s) == 1 and s[0]["total_cents"] == 1679 and len(s[0]["lines"]) == 3


def test_table_kitchen_void_split_and_payment_by_line(tablet, server):
    p = tablet
    open_drawer(p)
    open_table(p)
    add(p, SOUP, 2)
    expect_rows(p, [[2, ""]])
    one_note(p, plain(p))
    expect_rows(p, [[1, ""], [1, FREE]])
    p.click("#send-button")
    expect(p.locator("#send-button")).to_contain_text("kööki saadetud")
    t = server.api("/api/v1/kitchen/tickets")
    assert sorted((ln["quantity"], ln["note"] or "") for ln in t[0]["lines"]) == [(1, ""), (1, FREE)]

    # The kitchen has one plain soup. One more, "kaste eraldi": only the new one gets the note.
    expect(plain(p).locator(".note-btn")).to_be_disabled()
    add(p, SOUP)
    expect_rows(p, [[2, ""], [1, FREE]])
    plain(p).locator(".note-btn").click()
    expect(p.locator("#modal-content")).to_contain_text("köögis on juba 1 tk")
    p.locator(".note-chips button", has_text="kaste eraldi").click()
    p.click("#note-save")
    expect_rows(p, [[1, ""], [1, FREE], [1, "kaste eraldi"]])
    assert state(server) == [(1, 0, "kaste eraldi"), (1, 1, ""), (1, 1, FREE)]
    p.click("#send-button")
    expect(p.locator("#send-button")).to_contain_text("kööki saadetud")
    assert sorted((ln["quantity"], ln["note"]) for t in server.api("/api/v1/kitchen/tickets")
                  for ln in t["lines"] if ln["note"] == "kaste eraldi") == [(1, "kaste eraldi")]

    # Void the gluten-free one: the plain one stays, and the cook is told which.
    noted(p).locator(".void-btn").click()
    expect(p.locator("#dialog-title")).to_have_text(f"Tühista: {SOUP} ({FREE})")
    p.locator('.void-reasons [data-reason="CUSTOMER_CHANGED"]').click()
    p.click("#void-confirm")
    expect_rows(p, [[1, ""], [1, "kaste eraldi"]])
    v = next(t for t in server.api("/api/v1/kitchen/tickets") if t["void"])
    assert [(ln["quantity"], ln["note"]) for ln in v["lines"]] == [(1, f"TÜHISTA ({FREE}) – klient loobus")]

    # The guest with the sauce apart pays at another table.
    p.click("#table-move-button")
    p.click('#modal-content [data-move-mode="split"]')
    p.get_by_label(f"Rohkem: {SOUP} (kaste eraldi)").click()
    p.locator("#modal-content .table-card", has_text="Laud 02").click()
    p.click("#table-move-confirm")
    expect(p.locator("#order-message")).to_contain_text("1 toodet tõsteti lauda Laud 02")
    assert state(server) == [(1, 1, "")] and state(server, "Laud 02") == [(1, 1, "kaste eraldi")]
    wait_quote(p)
    p.click("#card-button")
    expect(p.locator("#bill-remaining")).to_have_text("5,90 €")
    p.click("#bill-confirm")
    expect(p.locator("#receipt")).to_contain_text("5,90")
    assert [x["total_cents"] for x in server.api("/api/v1/sales")] == [590]
    assert state(server, "Laud 02") == [(1, 1, "kaste eraldi")]


def test_a_discount_stays_on_its_own_line(phone, server):
    p = phone
    open_drawer(p)
    open_table(p)
    add(p, SOUP, 3)
    one_note(p, plain(p))
    expect_rows(p, [[2, ""], [1, FREE]])
    noted(p).locator(".discount-btn").click()
    expect(p.locator("#dialog-title")).to_have_text(f"Soodustus: {SOUP} ({FREE})")
    p.locator('.discount-pcts [data-pct="100"]').click()
    p.locator('.discount-reasons [data-reason="COMPLAINT"]').click()
    p.click("#discount-save")
    expect(noted(p).locator(".cart-discount")).to_contain_text("−100 %")
    expect(plain(p).locator(".cart-discount")).to_have_count(0)
    wait_quote(p)
    expect(p.locator("#subtotal")).to_have_text("11,80 €")
    # Taking the note away would join a free soup with two paid ones: refused, nothing changes.
    noted(p).locator(".note-btn").click()
    p.click("#note-clear")
    expect(p.locator("#order-message")).to_contain_text("Soodustusega rida ei jagata ega liideta")
    expect_rows(p, [[2, ""], [1, FREE]])
    assert sorted((ln["quantity"], ln["discount_pct"]) for ln in bill(server)["lines"]) == [(1, 100), (2, None)]


def test_courses_of_two_lines_and_equal_lines_join(phone, server):
    p = phone
    open_drawer(p)
    open_table(p)
    add(p, SOUP, 2)
    one_note(p, plain(p))
    expect_rows(p, [[1, ""], [1, FREE]])
    noted(p).locator(".course-btn").click()
    expect(noted(p).locator(".course-btn")).to_have_text("⏸ Käik 2")
    expect(plain(p).locator(".course-btn")).to_have_text("▶ Kohe")
    noted(p).locator(".note-btn").click()
    p.click("#note-clear")                                      # now they differ in the course only
    held = p.locator("#basket-items .cart-row", has=p.locator(".has-course"))
    expect(held.locator(".cart-note")).to_have_count(0)
    p.click("#send-button")
    expect(p.locator("#send-button")).to_contain_text("Kohe-tooted saadetud")
    held.locator(".course-btn").click()
    expect(held.locator(".course-btn")).to_have_text("⏸ Käik 3")
    held.locator(".course-btn").click()                         # "at once", like the other: one line of two
    expect_rows(p, [[2, ""]])
    assert state(server) == [(2, 1, "")]                         # one was sent, one waits for the send button
    expect(p.locator("#send-button")).to_contain_text("(1)")


def test_a_line_another_device_removed_is_not_noted_on_the_wrong_one(phone, server):
    p = phone
    open_drawer(p)
    open_table(p)
    add(p, SOUP, 2)
    one_note(p, plain(p))
    expect_rows(p, [[1, ""], [1, FREE]])
    plain(p).locator(".note-btn").click()                       # the dialog is open for the plain one …
    o = bill(server)
    keep = next(ln for ln in o["lines"] if ln["note"])
    r = httpx.put(f"{server.base}/api/v1/orders/{o['id']}/lines", headers=HEADERS, timeout=5, json={
        "version": o["version"], "lines": [{"product_id": keep["product_id"], "line_id": keep["line_id"], "quantity": 1, "note": FREE}]})
    assert r.status_code == 200, r.text                          # … which another device takes off meanwhile
    p.fill("#note-input", "vegan")
    p.click("#note-save")
    expect(p.locator("#order-message")).to_be_visible()
    expect_rows(p, [[1, FREE]])
    assert state(server) == [(1, 0, FREE)]


def test_the_kitchen_got_it_while_the_note_was_being_typed(phone, server):
    p = phone
    open_drawer(p)
    open_table(p)
    add(p, SOUP, 2)
    expect_rows(p, [[2, ""]])
    plain(p).locator(".note-btn").click()
    o = bill(server)
    r = httpx.post(f"{server.base}/api/v1/orders/{o['id']}/kitchen", json={"version": o["version"]}, timeout=5,
                   headers={**HEADERS, "Idempotency-Key": "other-device-1"})
    assert r.status_code == 201, r.text
    expect(p.locator("#send-button")).to_contain_text("kööki saadetud", timeout=10_000)   # heard here, behind the dialog
    p.fill("#note-input", FREE)
    p.click("#note-save")
    expect(p.locator("#order-message")).to_contain_text("Rida on vahepeal muutunud")
    expect_rows(p, [[2, ""]])
    assert state(server) == [(2, 2, "")]


def test_a_managers_pin_approves_the_line_it_was_asked_for(till, auth_server):  # noqa: F811
    login(till, "Kati", "4829")
    open_drawer(till)
    open_table(till)
    add(till, SOUP, 2)
    one_note(till, plain(till))
    expect_rows(till, [[1, ""], [1, FREE]])
    noted(till).locator(".discount-btn").click()
    till.locator('.discount-pcts [data-pct="25"]').click()
    till.locator('.discount-reasons [data-reason="REGULAR"]').click()
    till.fill("#approver-pin", "7351")
    till.click("#discount-save")
    expect(noted(till).locator(".cart-discount")).to_contain_text("−25 %")
    expect(plain(till).locator(".cart-discount")).to_have_count(0)
    till.click("#send-button")
    expect(till.locator("#send-button")).to_contain_text("kööki saadetud")
    plain(till).locator(".void-btn").click()
    till.locator('.void-reasons [data-reason="WRONG_ITEM"]').click()
    till.fill("#approver-pin", "7351")
    till.click("#void-confirm")
    expect(till.locator("#order-message")).to_contain_text(f"Tühistatud 1 × {SOUP}")
    expect_rows(till, [[1, FREE]])
