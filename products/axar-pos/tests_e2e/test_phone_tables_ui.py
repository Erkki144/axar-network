"""F110: the till's day list hid its third column on a phone, and every list of the stock looked the same way: with two
warehouses the quantity itself was gone. Every list is filled here and measured as a person sees it."""

from __future__ import annotations

import os
import uuid

import pytest
from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_office_harmony_ui import MEASURE
from test_stock_forms_ui import add_goods, api, tab

KG = 1_000_000


def send(p, path, body, status=201):
    got = p.evaluate("""async ([path, body, key]) => { const r = await fetch('/api/v1/inventory/' + path, { method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Tenant-ID': 'demo', 'X-Cashier-ID': 'kontor', 'X-Role': 'manager',
        'Idempotency-Key': key }, body: JSON.stringify(body) }); return [r.status, await r.json()]; }""",
                     [path, body, str(uuid.uuid4())])
    assert got[0] == status, got
    return got[1]


@pytest.fixture
def filled(page):  # noqa: F811
    """Two warehouses and at least one row in every list."""
    p = page
    open_inventory(p)
    add_goods(p, "Jahu", "Sai")
    flour, bread = (x["id"] for x in sorted(api(p, "/api/v1/inventory/items")[1], key=lambda x: x["name"]))
    first = api(p, "/api/v1/inventory/warehouses")[1][0]
    cold = send(p, "warehouses", {"location_id": first["location_id"], "code": "KYLM", "name": "Külmladu", "is_default": False})
    sup = send(p, "suppliers", {"code": "TALU", "name": "Talu OÜ"})["id"]
    d = send(p, "documents", {"supplier_id": sup, "doc_type": "invoice", "doc_no": "T-1", "doc_date": "2026-12-20",
                              "warehouse_id": first["id"], "lines": [{"item_id": flour, "qty_micro": 10 * KG, "net_cents": 2000, "vat_rate_bp": 2400}]})
    send(p, f"documents/{d['id']}/post", {}, 200)
    send(p, "transfers", {"from_warehouse_id": first["id"], "to_warehouse_id": cold["id"], "lines": [{"item_id": flour, "qty_micro": KG}]})
    send(p, "write-offs", {"warehouse_id": first["id"], "reason": "spoiled", "lines": [{"item_id": flour, "qty_micro": KG}]})
    send(p, "recipes", {"output_item_id": bread, "valid_from": "2026-01-01", "yield_micro": 2 * KG, "lines": [{"item_id": flour, "qty_micro": KG}]})
    send(p, "production", {"output_item_id": bread, "warehouse_id": first["id"], "batches": 1})
    tab(p, "stock")                                                    # each tab reads its own list again
    return p


def test_the_name_of_a_column_stands_at_the_edge_of_its_numbers(filled):
    """On a computer "Kogus" stood at the left edge of its column and the numbers at the right one."""
    p, checked = filled, 0
    p.set_viewport_size({"width": 1280, "height": 900})
    for name in ("invoices", "stock", "transfers", "writeoffs", "production"):
        tab(p, name)
        expect(p.locator(".office-main table.stock-rows").first).to_be_visible()
        off = p.evaluate("""() => [...document.querySelectorAll('.office-main table.stock-rows')].flatMap((t) =>
          [...t.tBodies[0].rows].flatMap((tr) => [...tr.cells].map((c, i) => [c, t.tHead.rows[0].cells[i]])
            .filter(([c, h]) => c.colSpan === 1 && h && h.textContent && c.classList.contains('num'))
            .map(([c, h]) => [h.textContent, getComputedStyle(h).textAlign === getComputedStyle(c).textAlign])))""")
        assert off and all(same for _, same in off), (name, off)
        checked += len(off)
    assert checked > 8


def test_no_list_of_the_stock_loses_a_column_on_a_phone(filled):
    p, wrong, lists = filled, [], 0
    p.set_viewport_size({"width": 390, "height": 844})

    def look(name):
        nonlocal lists
        p.wait_for_timeout(150)
        lists += p.locator(".office-main table.stock-rows tbody tr").count() > 0
        wrong.extend(f"{name}: {x}" for x in p.evaluate(MEASURE))
        if os.environ.get("AXAR_SHOTS"):
            p.screenshot(path=f"{os.environ['AXAR_SHOTS']}/tel-{name}.png", full_page=True)

    for name in ("invoices", "stock", "items", "transfers", "writeoffs", "production", "warehouses"):
        tab(p, name)
        expect(p.locator(".office-main table.stock-rows").first).to_be_visible()
        look(name)
    tab(p, "stock")
    row = p.locator(".inv-stock tr").filter(has_text="Külmladu")
    expect(row.locator("td[data-label='Kogus']")).to_have_text("1 kg")
    expect(row.locator("td[data-label='Kogus']")).to_be_visible()
    p.get_by_role("button", name="Laokaart: Jahu").first.click()
    expect(p.locator(".inv-card")).to_be_visible()
    look("laokaart")
    tab(p, "counts")
    p.click("#cnt-new")
    expect(p.locator(".cnt-qty").first).to_be_visible()
    look("lugemine")
    tab(p, "invoices")
    p.click("#inv-suppliers")
    expect(p.locator(".sup-list")).to_be_visible()
    look("tarnijad")
    assert lists == 10
    assert not wrong, "\n".join(wrong)


def test_the_buttons_of_goods_fit_on_a_phone(page):  # noqa: F811
    """F122: "Muuda" stood beyond the edge of the screen, next to a button as wide as the row."""
    p = page
    open_inventory(p)
    add_goods(p, "Jahu")
    p.set_viewport_size({"width": 390, "height": 844})
    tab(p, "items")
    row = p.locator(".grp-items tbody tr")
    expect(row).to_have_count(1)
    boxes = [b.bounding_box() for b in row.get_by_role("button").all()]
    assert len(boxes) == 3 and all(b["x"] >= 0 and b["x"] + b["width"] <= 390 and b["height"] >= 44 for b in boxes), boxes
    for a, b in zip(boxes, boxes[1:]):                       # the name, "Muuda", the other
        assert a["x"] + a["width"] <= b["x"] or a["y"] + a["height"] <= b["y"], boxes      # not on top of each other
    row.get_by_role("button", name="Muuda: Jahu").click()
    expect(p.locator("#item-edit-name")).to_have_value("Jahu")
