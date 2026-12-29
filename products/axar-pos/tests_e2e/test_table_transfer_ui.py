"""Owner 07.12 ("tõsta lauda", "ühenda arved"): one button moves the bill to a free table
or joins it to the bill of an occupied table; the kitchen history goes with it."""

from __future__ import annotations

from playwright.sync_api import expect

from conftest import HEADERS
from test_cashier_ui import add, open_drawer, wait_quote
from test_kitchen_routes_ui import call
from test_line_notes_ui import note


def open_table(page, name, items):
    page.locator("#table-grid .table-card", has_text=name).click()
    for item in items:
        add(page, item)
    wait_quote(page)


def card(page, name):
    return page.locator("#table-grid .table-card", has_text=name).first


def test_move_a_sent_bill_to_a_free_table(tablet, server):
    open_drawer(tablet)
    tablet.click('[data-mode="tables"]')
    open_table(tablet, "Laud 01", ["Päevasupp", "Päevasupp"])
    tablet.click("#send-button")
    expect(tablet.locator("#send-button")).to_contain_text("kööki saadetud")
    tablet.click("#table-move-button")
    target = tablet.locator('#modal-content .table-card[data-action="move"]', has_text="Laud 02")
    expect(target).to_contain_text("Vaba")
    expect(tablet.locator("#table-move-confirm")).to_be_disabled()
    target.click()
    tablet.click("#table-move-confirm")
    expect(tablet.locator("#order-message")).to_contain_text("Laud 01 tõsteti: Laud 02")
    expect(card(tablet, "Laud 02")).to_contain_text("2 tk")
    expect(card(tablet, "Laud 01")).to_contain_text("Vaba")
    expect(tablet.locator("#send-button")).to_contain_text("kööki saadetud")   # kitchen history came along
    tables = {t["name"]: t["open_order"] for t in server.api("/api/v1/tables")}
    assert tables["Laud 01"] is None and tables["Laud 02"]["item_count"] == 2


def test_merge_two_tables_into_one_bill(tablet, server):
    open_drawer(tablet)
    tablet.click('[data-mode="tables"]')
    open_table(tablet, "Laud 02", ["Mineraalvesi 0,5 l"])
    open_table(tablet, "Laud 01", ["Päevasupp"])
    tablet.click("#table-move-button")
    target = tablet.locator('#modal-content .table-card[data-action="merge"]', has_text="Laud 02")
    expect(target).to_contain_text("Ühenda · 1 tk")
    target.click()
    expect(tablet.locator("#table-move-confirm")).to_have_text("Ühenda arve lauda Laud 02")
    tablet.click("#table-move-confirm")
    expect(tablet.locator("#order-message")).to_contain_text("Laud 01 arve liideti: Laud 02")
    expect(tablet.locator("#basket-items .cart-row")).to_have_count(2)
    expect(tablet.locator("#subtotal")).to_have_text("7,70 €")                  # 5,90 + 1,80
    expect(card(tablet, "Laud 01")).to_contain_text("Vaba")
    expect(card(tablet, "Laud 02")).to_contain_text("2 tk")


def test_two_tables_with_the_same_item_noted_differently(tablet, server):
    """ROADMAP_ONE 1.4: "gluteenivaba" and the plain one stand side by side; then one is taken to a third table."""
    open_drawer(tablet)
    tablet.click('[data-mode="tables"]')
    open_table(tablet, "Laud 02", ["Päevasupp"])
    note(tablet, "Päevasupp", text="gluteenivaba")
    expect(tablet.locator(".cart-note")).to_have_text("↳ gluteenivaba")
    open_table(tablet, "Laud 01", ["Päevasupp"])
    tablet.click("#table-move-button")
    tablet.locator('#modal-content .table-card[data-action="merge"]', has_text="Laud 02").click()
    tablet.click("#table-move-confirm")
    expect(tablet.locator("#order-message")).to_contain_text("Laud 01 arve liideti: Laud 02")
    expect(tablet.locator("#basket-items .cart-row")).to_have_count(2)
    expect(tablet.locator(".cart-note")).to_have_text(["↳ gluteenivaba"])
    expect(tablet.locator("#subtotal")).to_have_text("11,80 €")
    expect(card(tablet, "Laud 01")).to_contain_text("Vaba")
    add(tablet, "Päevasupp")                                                   # the merged bill can be changed
    expect(tablet.locator("#subtotal")).to_have_text("17,70 €")
    tablet.click("#send-button")
    expect(tablet.locator("#send-button")).to_contain_text("kööki saadetud")
    [ticket] = server.api("/api/v1/kitchen/tickets")
    assert sorted((ln["quantity"], ln["note"] or "") for ln in ticket["lines"]) == [(1, "gluteenivaba"), (2, "")]

    # Table 3 has a plain one; the noted one goes there and stays a line of its own.
    open_table(tablet, "Laud 03", ["Päevasupp"])
    card(tablet, "Laud 02").click()
    expect(tablet.locator("#basket-title")).to_contain_text("Laud 02 · arve")
    tablet.click("#table-move-button")
    tablet.click('#modal-content [data-move-mode="split"]')
    tablet.get_by_label("Rohkem: Päevasupp (gluteenivaba)").click()
    tablet.locator('#modal-content .table-card[data-action="merge"]', has_text="Laud 03").click()
    tablet.click("#table-move-confirm")
    expect(tablet.locator("#order-message")).to_contain_text("1 toodet tõsteti lauda Laud 03")
    expect(tablet.locator("#subtotal")).to_have_text("11,80 €")
    tables = {t["name"]: t["open_order"] for t in server.api("/api/v1/tables")}
    there = server.api(f"/api/v1/orders/{tables['Laud 03']['id']}")
    assert [(ln["quantity"], ln["sent_quantity"], ln["note"]) for ln in there["lines"]] == [(1, 0, None), (1, 1, "gluteenivaba")]


def test_a_discount_on_one_of_two_equal_items_is_not_merged_silently(tablet, server):
    open_drawer(tablet)
    tablet.click('[data-mode="tables"]')
    open_table(tablet, "Laud 02", ["Päevasupp"])
    open_table(tablet, "Laud 01", ["Päevasupp"])
    o = next(t["open_order"] for t in server.api("/api/v1/tables") if t["name"] == "Laud 02")
    soup = server.api(f"/api/v1/orders/{o['id']}")["lines"][0]["product_id"]
    call(server, "PUT", f"/api/v1/orders/{o['id']}/lines/{soup}/discount",
         {"version": o["version"], "pct": 10, "reason_code": "STAFF"})
    tablet.click("#table-move-button")
    tablet.locator('#modal-content .table-card[data-action="merge"]', has_text="Laud 02").click()
    tablet.click("#table-move-confirm")
    expect(tablet.locator("#modal-content")).to_contain_text("erinev soodustus")
    expect(card(tablet, "Laud 01")).to_contain_text("1 tk")


def test_split_some_items_to_a_free_table(tablet, server):
    """Owner 08.12: one guest pays separately – their items go to another table."""
    open_drawer(tablet)
    tablet.click('[data-mode="tables"]')
    open_table(tablet, "Laud 01", ["Päevasupp", "Päevasupp", "Mineraalvesi 0,5 l"])
    tablet.click("#send-button")
    expect(tablet.locator("#send-button")).to_contain_text("kööki saadetud")
    tablet.click("#table-move-button")
    tablet.click('#modal-content [data-move-mode="split"]')
    expect(tablet.locator("#table-move-confirm")).to_have_text("Vali tooted")
    tablet.locator('#modal-content .split-items [data-product="Päevasupp"] button[aria-label^="Rohkem"]').click()
    expect(tablet.locator('#modal-content .split-items [data-product="Päevasupp"] .qty-count')).to_have_text("1 / 2")
    tablet.locator('#modal-content .table-card', has_text="Laud 02").click()
    expect(tablet.locator("#table-move-confirm")).to_have_text("Tõsta 1 toodet lauda Laud 02")
    tablet.click("#table-move-confirm")
    expect(tablet.locator("#order-message")).to_contain_text("1 toodet tõsteti lauda Laud 02")
    expect(tablet.locator("#subtotal")).to_have_text("7,70 €")                  # 5,90 + 1,80 stay on Laud 01
    expect(card(tablet, "Laud 02")).to_contain_text("1 tk")
    tables = {t["name"]: t["open_order"] for t in server.api("/api/v1/tables")}
    assert tables["Laud 01"]["item_count"] == 2 and tables["Laud 02"]["item_count"] == 1
    moved = server.api(f"/api/v1/orders/{tables['Laud 02']['id']}")
    assert [(ln["quantity"], ln["sent_quantity"]) for ln in moved["lines"]] == [(1, 1)]   # already in the kitchen
    # Choosing every item is refused in the dialog: that is "Kogu arve".
    tablet.click("#table-move-button")
    tablet.click('#modal-content [data-move-mode="split"]')
    for name in ("Päevasupp", "Mineraalvesi 0,5 l"):
        tablet.locator(f'#modal-content .split-items [data-product="{name}"] button[aria-label^="Rohkem"]').click()
    tablet.locator('#modal-content .table-card', has_text="Laud 03").click()
    expect(tablet.locator("#table-move-confirm")).to_be_disabled()


def test_the_kitchen_screen_names_the_table_the_food_goes_to(browser, tablet, server):
    """F66: the cook sees the new table by itself, for a split and then for a merge."""
    open_drawer(tablet)
    tablet.click('[data-mode="tables"]')
    open_table(tablet, "Laud 01", ["Päevasupp", "Päevasupp"])
    tablet.click("#send-button")
    expect(tablet.locator("#send-button")).to_contain_text("kööki saadetud")
    kitchen = browser.new_context(extra_http_headers=HEADERS, viewport={"width": 1024, "height": 768}).new_page()
    kitchen.goto(f"{server.base}/one/")
    kitchen.click('[data-mode="kitchen"]')
    ticket = kitchen.locator("#kds-grid .ticket").first
    expect(ticket.locator(".ticket-head")).to_contain_text("Laud 01 · #")
    order = next(t["open_order"] for t in server.api("/api/v1/tables") if t["name"] == "Laud 01")
    tables = {t["name"]: t["id"] for t in server.api("/api/v1/tables")}
    soup = server.api("/api/v1/kitchen/tickets")[0]["lines"][0]["product_id"]
    call(server, "POST", f"/api/v1/orders/{order['id']}/split",
         {"version": order["version"], "table_id": tables["Laud 02"], "lines": [{"product_id": soup, "quantity": 1}]})
    expect(ticket.locator("li")).to_have_count(2, timeout=8000)
    expect(ticket.locator(".to-table")).to_have_text("→ Laud 02")
    expect(ticket.locator(".ticket-moved")).to_have_count(0)
    rest, there = (next(t["open_order"] for t in server.api("/api/v1/tables") if t["name"] == n) for n in ("Laud 01", "Laud 02"))
    call(server, "POST", f"/api/v1/orders/{rest['id']}/merge",
         {"version": rest["version"], "target_order_id": there["id"], "target_version": there["version"]})
    expect(ticket.locator(".ticket-head")).to_contain_text("Laud 02 · #", timeout=8000)
    expect(ticket.locator(".ticket-moved")).to_have_text("enne Laud 01")
    expect(ticket.locator("li")).to_have_text(["2 × PäevasuppKÖÖK"])
    expect(card(tablet, "Laud 02")).to_contain_text("Köögis", timeout=8000)
    kitchen.context.close()
