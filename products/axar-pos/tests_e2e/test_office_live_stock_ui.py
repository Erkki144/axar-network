"""The stock list of the office shows a change booked while the office was still opening (F91)."""

from __future__ import annotations

import threading

from playwright.sync_api import expect

from test_catalog_ui import second
from test_inventory_ui import page  # noqa: F401  (fixture)


def test_a_change_between_the_list_and_the_live_channel_is_shown(page):  # noqa: F811
    """The list is read first and the live channel opens after it; what is booked in between came to neither."""
    p, srv = page, page.srv
    item = second(srv, "POST", "/api/v1/inventory/items", {"sku": "MORSS", "name": "Morss", "kind": "resale", "uom": "pcs"})
    wh = second(srv, "GET", "/api/v1/inventory/warehouses")[0]["id"]
    held, opened = [], threading.Event()
    p.route("**/api/v1/events/stream**", lambda r: (held.append(r), opened.set()) if not held else r.continue_())
    p.goto(f"{srv.base}/office/")
    p.click('[data-tab="invoices"]')
    p.locator('[data-tab="stock"]').click()
    expect(p.locator("#inv-body")).to_contain_text("Laos pole veel midagi")
    assert opened.is_set()
    second(srv, "POST", "/api/v1/inventory/write-offs", {"warehouse_id": wh, "reason": "damaged", "note": None,
                                                         "lines": [{"item_id": item["id"], "qty_micro": 2_000_000}]})
    held[0].continue_()
    expect(p.locator("tr[data-item='MORSS']")).to_contain_text("−2 tk")
