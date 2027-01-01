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
    p.click('[data-tab="invoices"]')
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

    row.get_by_role("button", name="Laokaart: Kartul").click()
    for kind, label, title in (
        ("receipt", "Ostudokument", "Saateleht SL-1"),
        ("supplier_return", "Algne ostudokument", "Saateleht SL-1"),
        ("invoice_adjustment", "Ostudokument", "Ostuarve ARVE-1"),
    ):
        step = p.locator(f"tr[data-kind='{kind}']")
        step.get_by_text(label, exact=True).click()
        doc = step.locator(".movement-document")
        expect(doc).to_contain_text(title)
        expect(doc.locator(".movement-document-line")).to_have_count(1 if kind == "receipt" else 0)

    p.locator('[data-tab="invoices"]').click()
    received = p.locator("tr[data-doc='SL-1']").first
    received.get_by_text("Laokanded", exact=True).click()
    moves = received.locator(".purchase-stock-movements li")
    expect(moves).to_have_count(2)
    expect(received.locator(".purchase-stock-movements li[data-kind='receipt']")).to_contain_text("10 kg")
    expect(received.locator(".purchase-stock-movements li[data-kind='supplier_return']")).to_contain_text("−2 kg")
    invoice = p.locator("tr[data-doc='ARVE-1']").first
    invoice.get_by_text("Laokanded", exact=True).click()
    adjustment = invoice.locator(".purchase-stock-movements li")
    expect(adjustment).to_have_count(1)
    expect(adjustment).to_contain_text("Kogus ei muutunud")
    expect(adjustment).to_contain_text("laoväärtuse muutus 8,00 €")
    proof = invoice.locator(".purchase-cost-evidence")
    expect(proof).to_contain_text("hinnavahe 10,00 €")
    expect(proof).to_contain_text("Laoväärtuse muutus 8,00 €")
    expect(proof).to_contain_text("müüdud kauba kulu muutus 0,00 €")
    expect(proof).to_contain_text("avatud hinnavahe 2,00 €")
    expect(proof).to_contain_text("1 hinnavahe(t) vajab lahendamist.")
    expect(proof).to_contain_text("mitte raamatupidamise vastuvõtukinnitus")
    p.click("#office-tab-today")
    p.click("#office-tab-recon")
    p.click("#recon-run")
    overall = p.locator('[data-check="R10.stock_ledger"]')
    expect(overall).to_have_class("recon-row warning")
    expect(overall.locator(".recon-purchase-cost")).to_contain_text(
        "Ostuarve ARVE-1: 1 lahendamata hinnavahe(t) · netosumma 2,00 €")



def test_a_bottle_back_from_a_mixed_sale_is_shown_as_an_open_variance(page):  # noqa: F811
    """AION 20:29 (#198): 2 older + 10 new bottles; the till sells 4 (a mix), one comes back into stock
    with a refund; the invoice says 20,00 € instead of 10,00 €. Hand-computed: 8 new bottles are surely
    on hand (+8,00 €), 2,00 € cannot be placed - open, named, not COGS."""
    import time
    import uuid

    p, srv = page, page.srv
    mgr = {**HEADERS, "X-Role": "manager"}

    def call(path, body):
        r = httpx.post(f"{srv.base}{path}", json=body, headers={**mgr, "Idempotency-Key": str(uuid.uuid4())},
                       timeout=10)
        assert r.status_code in (200, 201), r.text
        return r.json()

    wh = next(w for w in srv.api("/api/v1/inventory/warehouses") if w["is_default"])["id"]
    reg = next(r for r in srv.api("/api/v1/registers") if r["code"] == "KASSA1")["id"]
    prod = srv.api("/api/v1/products")[0]
    item = call("/api/v1/inventory/items", {"sku": "PUDEL", "name": "Pudel", "kind": "resale", "uom": "pcs"})["id"]
    call("/api/v1/inventory/sell-item", {"product_id": prod["id"], "item_id": item})
    sup = call("/api/v1/inventory/suppliers", {"code": "JOOK", "name": "Joogid OÜ"})["id"]

    def doc(no, qty, net, doc_type="delivery_note", matches=None):
        d = call("/api/v1/inventory/documents", {
            "supplier_id": sup, "doc_type": doc_type, "doc_no": no, "doc_date": "2026-03-10", "warehouse_id": wh,
            "freight_cents": 0, "matches_document_id": matches,
            "lines": [{"item_id": item, "qty_micro": qty * KG, "net_cents": net, "vat_rate_bp": 2400}]})
        call(f"/api/v1/inventory/documents/{d['id']}/post", {})
        return d["id"]

    def settled(pred):
        for _ in range(100):                                   # the in-process worker applies stock events
            s = next((x for x in srv.api("/api/v1/inventory/stock") if x["item_id"] == item), None)
            if s and pred(s):
                return s
            time.sleep(0.1)
        raise AssertionError(s)

    doc("SL-0", 2, 200)
    note = doc("SL-1", 10, 1000)
    httpx.post(f"{srv.base}/api/v1/drawer/open", json={"register_id": reg, "opening_float_cents": 0},
               headers=mgr, timeout=10)
    sale = call("/api/v1/sales/cash", {"register_id": reg, "lines": [{"product_id": prod["id"], "quantity": 4}],
                                       "tendered_cents": prod["price_cents"] * 4})
    settled(lambda s: s["qty_micro"] == 8 * KG)
    call(f"/api/v1/sales/{sale['id']}/refunds", {"register_id": reg, "reason": "klient tagastas",
                                                 "lines": [{"line_no": 1, "quantity": 1, "disposition": "restock"}]})
    settled(lambda s: s["qty_micro"] == 9 * KG)
    doc("ARVE-1", 10, 2000, "invoice", note)
    recon = srv.api("/api/v1/inventory/reconciliation")
    assert (recon["ok"], recon["price_variance_open_cents"]) == (True, 200), recon

    open_inventory(p)
    p.locator('[data-tab="stock"]').click()
    v = p.locator("#inv-variances tbody tr")
    expect(v).to_have_count(1)
    expect(v).to_contain_text("ARVE-1")
    expect(v).to_contain_text("Pudel")
    expect(v).to_contain_text("2,00 €")
    expect(v).to_contain_text("pole teada, kumb partii")


def test_invoice_before_the_refund_the_office_sees_the_difference_back_in_stock(page):  # noqa: F811
    """#198 (PRIME 19.12): delivery note 10 bottles / 10,00 €, the till sells all 10, THEN the invoice
    says 20,00 € (+10,00 € to COGS), then all 10 come back into stock with a refund. Hand-computed:
    stock 10 pcs / 20,00 € (10,00 € original + 10,00 € late share back), COGS 0, nothing open. The stock
    card names the step; reconciliation is ok."""
    import time
    import uuid

    p, srv = page, page.srv
    mgr = {**HEADERS, "X-Role": "manager"}

    def call(path, body):
        r = httpx.post(f"{srv.base}{path}", json=body, headers={**mgr, "Idempotency-Key": str(uuid.uuid4())},
                       timeout=10)
        assert r.status_code in (200, 201), r.text
        return r.json()

    wh = next(w for w in srv.api("/api/v1/inventory/warehouses") if w["is_default"])["id"]
    reg = next(r for r in srv.api("/api/v1/registers") if r["code"] == "KASSA1")["id"]
    prod = srv.api("/api/v1/products")[0]
    item = call("/api/v1/inventory/items", {"sku": "PUDEL", "name": "Pudel", "kind": "resale", "uom": "pcs"})["id"]
    call("/api/v1/inventory/sell-item", {"product_id": prod["id"], "item_id": item})
    sup = call("/api/v1/inventory/suppliers", {"code": "JOOK", "name": "Joogid OÜ"})["id"]

    def doc(no, net, doc_type="delivery_note", matches=None):
        d = call("/api/v1/inventory/documents", {
            "supplier_id": sup, "doc_type": doc_type, "doc_no": no, "doc_date": "2026-03-10", "warehouse_id": wh,
            "freight_cents": 0, "matches_document_id": matches,
            "lines": [{"item_id": item, "qty_micro": 10 * KG, "net_cents": net, "vat_rate_bp": 2400}]})
        call(f"/api/v1/inventory/documents/{d['id']}/post", {})
        return d["id"]

    def settled(pred):
        for _ in range(100):                                   # the in-process worker applies stock events
            s = next((x for x in srv.api("/api/v1/inventory/stock") if x["item_id"] == item), None)
            if s and pred(s):
                return s
            time.sleep(0.1)
        raise AssertionError(s)

    note = doc("SL-1", 1000)
    httpx.post(f"{srv.base}/api/v1/drawer/open", json={"register_id": reg, "opening_float_cents": 0},
               headers=mgr, timeout=10)
    sale = call("/api/v1/sales/cash", {"register_id": reg, "lines": [{"product_id": prod["id"], "quantity": 10}],
                                       "tendered_cents": prod["price_cents"] * 10})
    settled(lambda s: s["qty_micro"] == 0)
    doc("ARVE-1", 2000, "invoice", note)
    assert srv.api("/api/v1/inventory/reconciliation")["cogs_cents"] == 2000          # 10 + 10 € late
    call(f"/api/v1/sales/{sale['id']}/refunds", {"register_id": reg, "reason": "klient tagastas",
                                                 "lines": [{"line_no": 1, "quantity": 10, "disposition": "restock"}]})
    settled(lambda s: s["qty_micro"] == 10 * KG and s["value_cents"] == 2000)
    recon = srv.api("/api/v1/inventory/reconciliation")
    assert (recon["ok"], recon["cogs_cents"], recon["price_variance_open_cents"]) == (True, 0, 0), recon

    open_inventory(p)
    p.locator('[data-tab="stock"]').click()
    row = p.locator("tr[data-item='PUDEL']")
    expect(row).to_contain_text("20,00 €")
    expect(p.locator("#inv-variances")).to_have_count(0)                   # nothing open
    row.locator("button").click()
    back = p.locator("tr[data-kind='refund_late_cost']")
    expect(back).to_have_count(1)
    expect(back).to_contain_text("Tagastus: arve hinnavahe tagasi lattu")
    expect(back).to_contain_text("10,00 €")
    expect(p.locator("tr[data-kind='refund_restock']")).to_contain_text("10,00 €")

    p.click("#office-tab-today")
    p.click("#office-tab-invoices")
    row = p.locator(f'#invoice-log > li[data-sale="{sale["id"]}"]')
    row.get_by_role("button", name="Ava arve").click()
    row.get_by_role("button", name="Näita laokandeid").click()
    proof = row.locator(".invoice-stock-proof")
    expect(proof).to_contain_text("Müük · Kontrollitud laokanded: 10,00 €")
    expect(proof).to_contain_text("Tagastus · Kontrollitud laokanded: −20,00 €")
    cost = row.get_by_role("region", name="Omahinna muutused")
    expect(cost).to_contain_text("Algne kaubakulu 10,00 €")
    expect(cost).to_contain_text("Kaubakulu praegu 0,00 €")
    for kind, label in [("invoice", "Selle müügi osa hinnavahest"), ("refund", "Tagastusega tühistatud hinnavahe")]:
        line = cost.locator(f'li[data-kind="{kind}"]')
        expect(line).to_contain_text("Ostuarve ARVE-1")
        expect(line).to_contain_text(label)
        expect(line).to_contain_text("10,00 €")
