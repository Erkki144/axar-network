"""Counting the shelves the easy way: find with a scanner or a name, cases and loose pieces, saved at once, looked over
before it is final. Two goods arrive (24 lemonade at € 1.00, 10 kg flour at € 2.00); a case of lemonade is 6 pieces.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_stocktake_ui import call, stock_of

SAVED = "Kõik loetu on salvestatud."


@pytest.fixture(params=[(1280, 800), (390, 844)], ids=["computer", "phone"])
def shelf(page, request):  # noqa: F811
    p, srv = page, page.srv
    loc = call(srv, "GET", "/api/v1/admin/locations")["locations"][0]["id"]
    whs = call(srv, "GET", "/api/v1/inventory/warehouses")
    wh = next((w for w in whs if w["location_id"] == loc and w["is_default"]), None) or call(
        srv, "POST", "/api/v1/inventory/warehouses", {"location_id": loc, "code": "W1", "name": "Kohviku ladu", "is_default": True})
    new = lambda sku, name, uom: call(srv, "POST", "/api/v1/inventory/items", {"sku": sku, "name": name, "kind": "resale", "uom": uom})["id"]  # noqa: E731
    p.lemon, p.flour, p.salt = new("LIMPS", "Limonaad", "pcs"), new("JAHU", "Jahu", "kg"), new("SOOL", "Meresool", "kg")
    call(srv, "POST", f"/api/v1/inventory/items/{p.lemon}/packs", {"name": "Kast 6", "qty_micro": 6_000_000, "barcode": "4740001"})
    sup = call(srv, "POST", "/api/v1/inventory/suppliers", {"code": "JOOK", "name": "Jook OÜ"})
    doc = call(srv, "POST", "/api/v1/inventory/documents", {
        "supplier_id": sup["id"], "doc_type": "delivery_note", "doc_no": "J-1", "doc_date": "2026-03-10", "warehouse_id": wh["id"],
        "freight_cents": 0, "matches_document_id": None, "lines": [
            {"item_id": p.lemon, "qty_micro": 24_000_000, "net_cents": 2400, "vat_rate_bp": 2400},
            {"item_id": p.flour, "qty_micro": 10_000_000, "net_cents": 2000, "vat_rate_bp": 2400}]})
    call(srv, "POST", f"/api/v1/inventory/documents/{doc['id']}/post")
    p.set_viewport_size({"width": request.param[0], "height": request.param[1]})
    open_inventory(p)
    p.click('[data-tab="counts"]')
    p.select_option("#cnt-wh", label=wh["name"])
    p.click("#cnt-new")
    expect(p.locator(".inv-count-lines")).to_be_visible()
    p.count = call(srv, "GET", "/api/v1/inventory/counts")[0]["id"]
    return p


def counted(p, item):
    lines = call(p.srv, "GET", f"/api/v1/inventory/counts/{p.count}")["lines"]
    return next((x["counted_qty_micro"] for x in lines if x["item_id"] == item), None)


def test_a_scan_two_cases_five_loose_and_the_next_scan(shelf):
    p = shelf
    p.fill("#cnt-find", "4740001")
    p.press("#cnt-find", "Enter")
    row = p.locator('tr[data-item="LIMPS"]')
    expect(row.locator(".cnt-pack")).to_be_focused()                       # the code is on the case: how many cases
    p.keyboard.type("3")
    p.keyboard.press("Enter")
    expect(row.locator(".cnt-qty")).to_be_focused()
    p.keyboard.type("5")
    expect(row.locator(".cnt-total")).to_have_text("= 23 tk")
    p.keyboard.press("Enter")
    expect(p.locator("#cnt-find")).to_be_focused()                         # ready for the next code
    expect(p.locator("#cnt-saved")).to_have_text(SAVED)
    assert counted(p, p.lemon) == 23_000_000
    p.keyboard.type("jahu")
    expect(row).to_be_hidden()
    p.keyboard.press("Enter")
    expect(p.locator('tr[data-item="JAHU"] .cnt-qty')).to_be_focused()
    p.keyboard.type("10")
    p.keyboard.press("Enter")
    p.click("#cnt-check")
    expect(p.locator("#cnt-review")).to_contain_text("Limonaad: arvel 24 tk, loetud 23 tk, vahe −1 tk")
    expect(p.locator("#cnt-review")).not_to_contain_text("Lugemata")
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    p.click("#cnt-post")
    expect(p.locator("#inv-body")).to_contain_text("Kinnitatud: ülejääk 0,00 €, puudujääk 1,00 €")
    assert stock_of(p.srv, p.lemon) == [(23_000_000, 2300)]


def test_what_was_not_counted_is_named_before_the_count_is_final(shelf):
    p = shelf
    p.locator('tr[data-item="JAHU"] .cnt-qty').fill("9")
    p.click("#cnt-check")
    expect(p.locator("#cnt-review")).to_contain_text("Lugemata 1: Limonaad")
    p.click("#cnt-show-left")
    expect(p.locator('tr[data-item="LIMPS"] .cnt-pack')).to_be_focused()
    expect(p.locator('tr[data-item="JAHU"]')).to_be_hidden()
    expect(p.locator("#cnt-review")).to_be_hidden()
    p.keyboard.type("4")                                                    # typed after the look: looked over again
    p.click("#cnt-check")
    expect(p.locator("#cnt-review")).to_contain_text("Loetud 2 kaupa")
    p.locator("#cnt-left").uncheck()
    p.locator('tr[data-item="LIMPS"] .cnt-pack').fill("3")
    expect(p.locator("#cnt-post")).to_have_count(0)                         # nothing unseen can be confirmed


def test_a_number_waits_for_the_connection_with_the_moment_it_was_counted(shelf):
    p = shelf
    sent = []
    p.on("request", lambda r: r.method == "PUT" and sent.append(r.post_data_json["lines"]))
    p.route("**/api/v1/inventory/counts/*/lines*", lambda route: route.abort())
    p.locator('tr[data-item="JAHU"] .cnt-qty').fill("9")
    p.keyboard.press("Tab")
    expect(p.locator("#cnt-saved")).to_contain_text("Ühendust pole: 1 kaup ootab")
    p.click("#cnt-back")                                                    # nothing counted is left behind
    expect(p.locator('tr[data-item="JAHU"] .cnt-qty')).to_have_value("9")
    p.unroute("**/api/v1/inventory/counts/*/lines*")
    expect(p.locator("#cnt-saved")).to_have_text(SAVED, timeout=10_000)
    assert counted(p, p.flour) == 9_000_000
    assert sent[0][0]["counted_ago_s"] == 0 and sent[-1][0]["counted_ago_s"] >= 3


def test_two_people_count_one_warehouse_and_neither_wipes_out_the_other(shelf):
    p = shelf
    call(p.srv, "PUT", f"/api/v1/inventory/counts/{p.count}/lines", {"lines": [{"item_id": p.flour, "counted_qty_micro": 8_000_000}]})
    p.locator('tr[data-item="LIMPS"] .cnt-qty').fill("24")
    p.keyboard.press("Tab")
    expect(p.locator("#cnt-saved")).to_have_text(SAVED)
    expect(p.locator('tr[data-item="JAHU"] .cnt-qty')).to_have_value("8")   # and one sees what the other has counted
    assert (counted(p, p.lemon), counted(p, p.flour)) == (24_000_000, 8_000_000)


def test_goods_the_book_does_not_know_here_can_be_counted_too(shelf):
    p = shelf
    p.fill("#cnt-find", "meresool")
    expect(p.locator(".cnt-none")).to_contain_text("sellist kaupa pole")
    p.click(".cnt-add")
    expect(p.locator('tr[data-item="SOOL"] .cnt-qty')).to_be_focused()
    p.keyboard.type("2")
    p.keyboard.press("Enter")
    expect(p.locator("#cnt-saved")).to_have_text(SAVED)
    assert counted(p, p.salt) == 2_000_000
