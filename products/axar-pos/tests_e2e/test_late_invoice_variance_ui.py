"""Owner gate 18.12: a late invoice price difference that cannot be followed to the goods is shown
to the office as an open variance - never hidden in COGS, never added to stock by a guess.

Delivery note 10 kg / 10,00 €, 2 kg returned to the supplier, the invoice says 20,00 €. Expected
(computed by hand): the 8 kg still on hand carry 8,00 € more (stock 16,00 €), the 2,00 € of the
returned goods is an open variance with its reason, under Laoseis, also after a reload."""

from __future__ import annotations

import httpx
from playwright.sync_api import expect

from conftest import HEADERS
from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)

KG = 1_000_000


def post(srv, path, body):
    r = httpx.post(f"{srv.base}{path}", json=body, headers=HEADERS, timeout=10)
    assert r.status_code in (200, 201), r.text
    return r.json()


def document(srv, sup, wh, item, no, net, doc_type="delivery_note", matches=None):
    d = post(srv, "/api/v1/inventory/documents", {
        "supplier_id": sup, "doc_type": doc_type, "doc_no": no, "doc_date": "2026-03-10", "warehouse_id": wh,
        "freight_cents": 0, "matches_document_id": matches,
        "lines": [{"item_id": item, "qty_micro": 10 * KG, "net_cents": net, "vat_rate_bp": 2400}]})
    post(srv, f"/api/v1/inventory/documents/{d['id']}/post", {})
    return d["id"]


def test_open_variance_of_a_late_invoice_is_shown_not_booked_as_cogs(page):  # noqa: F811
    p, srv = page, page.srv
    wh = next(w for w in srv.api("/api/v1/inventory/warehouses") if w["is_default"])["id"]
    item = post(srv, "/api/v1/inventory/items", {"sku": "KARTUL", "name": "Kartul", "kind": "ingredient",
                                                 "uom": "kg"})["id"]
    sup = post(srv, "/api/v1/inventory/suppliers", {"code": "TALU", "name": "Talu OÜ"})["id"]
    note = document(srv, sup, wh, item, "SL-1", 1000)

    open_inventory(p)
    p.locator('[data-tab="stock"]').click()
    expect(p.locator("tr[data-item='KARTUL']")).to_contain_text("10,00 €")
    expect(p.locator("#inv-variances")).to_have_count(0)                   # nothing open yet: no box

    post(srv, f"/api/v1/inventory/documents/{note}/returns", {"item_id": item, "qty_micro": 2 * KG,
                                                              "return_no": "TAG-1"})
    document(srv, sup, wh, item, "ARVE-1", 2000, "invoice", note)
    recon = srv.api("/api/v1/inventory/reconciliation")
    assert (recon["ok"], recon["cogs_cents"], recon["price_variance_open_cents"]) == (True, 0, 200)

    p.reload()
    p.click("#area-inventory")
    p.locator('[data-tab="stock"]').click()
    row = p.locator("tr[data-item='KARTUL']")
    expect(row).to_contain_text("8 kg")
    expect(row).to_contain_text("16,00 €")                                 # 8,00 € + 8 kg's share 8,00 €
    box = p.locator("#inv-variances")
    expect(box).to_contain_text("Avatud hinnavahed")
    expect(box).to_contain_text("ega müügikuluks")
    v = box.locator("tbody tr")
    expect(v).to_have_count(1)
    expect(v).to_contain_text("ARVE-1")
    expect(v).to_contain_text("Kartul")
    expect(v).to_contain_text("2,00 €")
    expect(v).to_contain_text("tagastati tarnijale")
