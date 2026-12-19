"""Office invoice log (P1-6): every invoice with its number, filters, detail, credit note,
receipt copy, CSV and per-register numbering in the real browser, read back after reload."""

from __future__ import annotations

import uuid

import httpx
from playwright.sync_api import expect

from test_office_admin import MANAGER, office, open_office, registers  # noqa: F401 - office is a fixture


def post(srv, path, body=None, key=True):
    h = {**MANAGER, **({"Idempotency-Key": str(uuid.uuid4())} if key else {})}
    r = httpx.post(f"{srv.base}{path}", json=body, headers=h, timeout=5)
    assert r.status_code in (200, 201), r.text
    return r.json()


def sale(srv, sku, qty, register="KASSA1"):
    reg = registers(srv)[register]
    product = next(x for x in srv.api("/api/v1/products") if x["sku"] == sku)
    return post(srv, "/api/v1/sales/cash",
                {"register_id": reg, "lines": [{"product_id": product["id"], "quantity": qty}],
                 "tendered_cents": 10_000})


def refund(srv, sale_id, line_no, qty, reason="klient tagastas"):
    return post(srv, f"/api/v1/sales/{sale_id}/refunds",
                {"register_id": registers(srv)["KASSA1"], "reason": reason,
                 "lines": [{"line_no": line_no, "quantity": qty}]})


def open_tab(p):
    open_office(p)
    p.click("#office-tab-invoices")
    expect(p.locator("#invoices-summary")).to_be_visible()


def test_office_invoice_log_lists_searches_refunds_and_exports(office):
    p, srv = office, office.srv
    post(srv, "/api/v1/drawer/open",
         {"register_id": registers(srv)["KASSA1"], "opening_float_cents": 5000}, key=False)
    r = httpx.put(f"{srv.base}/api/v1/admin/registers/{registers(srv)['KASSA1']}/receipt-series",
                  headers=MANAGER, json={"prefix": "K1", "next_number": 100}, timeout=5)
    assert r.status_code == 200, r.text
    first = sale(srv, "KOHV", 2)          # 5,00 €
    second = sale(srv, "RAAMAT", 1)       # 15,99 €
    assert (first["receipt_label"], second["receipt_label"]) == ("K1-000100", "K1-000101")
    assert refund(srv, first["id"], 1, 1)["refund_no"] == 1

    open_tab(p)
    expect(p.locator("#invoice-log li")).to_have_count(2)
    row = p.locator(f'#invoice-log [data-sale="{first["id"]}"]')
    expect(row).to_contain_text("Arve K1-000100")
    expect(row).to_contain_text("Osaliselt tagastatud")
    expect(row).to_contain_text("Kesklinna kohvik")
    expect(row).to_contain_text("Kassa 1")
    expect(row).to_contain_text("Sularaha")
    expect(row.locator('[data-fig="total"] dd')).to_have_text("5,00 €")
    expect(row.locator('[data-fig="refunded"] dd')).to_have_text("2,50 € (1)")
    expect(p.locator("#invoices-summary [data-fig='count'] dd")).to_have_text("2")
    expect(p.locator("#invoices-summary [data-fig='total'] dd")).to_have_text("20,99 €")
    expect(p.locator("#invoices-summary [data-fig='refunded'] dd")).to_have_text("2,50 € (1)")

    # Search by the printed number, from any day; an unknown number says so.
    p.fill("#invoices-search", "K1-000100")
    p.click("#invoices-search-go")
    expect(p.locator("#invoice-log li")).to_have_count(1)
    expect(p.locator("#office-body")).to_contain_text("Otsin kõigist päevadest")
    p.fill("#invoices-search", "K1-999999")
    p.click("#invoices-search-go")
    expect(p.locator("#office-body")).to_contain_text("ei leitud")
    expect(p.locator("#invoice-log")).to_have_count(0)
    p.click("#invoices-search-clear")
    expect(p.locator("#invoice-log li")).to_have_count(2)

    # Detail: lines, the credit note that references the invoice, and the receipt copy.
    p.click(f"#invoice-open-{first['receipt_no']}")
    detail = p.locator(f'[data-detail="{first["id"]}"]')
    expect(detail).to_contain_text("2 × Kohv")
    expect(detail).to_contain_text("Kreeditarve nr 1")
    expect(detail).to_contain_text("põhjus: klient tagastas")
    expect(detail).to_contain_text("2,50 €")
    p.click(f"#invoice-receipt-btn-{first['receipt_no']}")
    expect(p.locator(f"#invoice-receipt-{first['receipt_no']}")).to_contain_text("Tšekk nr K1-000100")
    expect(p.locator(f"#invoice-receipt-{first['receipt_no']}")).to_contain_text("Kohv")

    # Status and payment filters.
    p.select_option("#invoices-status", "partially_refunded")
    expect(p.locator("#invoice-log li")).to_have_count(1)
    expect(p.locator("#invoice-log")).to_contain_text("K1-000100")
    p.select_option("#invoices-status", "paid")
    expect(p.locator("#invoice-log li")).to_have_count(1)
    expect(p.locator("#invoice-log")).to_contain_text("K1-000101")
    p.select_option("#invoices-status", "")
    p.select_option("#invoices-method", "card")
    expect(p.locator("#office-body")).to_contain_text("arveid pole")
    p.select_option("#invoices-method", "")
    expect(p.locator("#invoice-log li")).to_have_count(2)

    # CSV of the same rows for the accountant.
    with p.expect_download() as dl:
        p.click("#invoices-csv")
    text = open(dl.value.path(), encoding="utf-8-sig").read()
    lines = text.splitlines()
    assert lines[0].startswith("Arve number;Üldnumber;")
    assert any("K1-000100" in ln and "Osaliselt tagastatud" in ln and "2,50" in ln for ln in lines[1:])
    assert any("K1-000101" in ln and "Kehtiv" in ln for ln in lines[1:])

    # Numbering: refused below the last issued number, then a new prefix/number takes effect.
    series = p.locator('#series-list [data-register="KASSA1"]')
    expect(series).to_contain_text("Seeria: K1")
    expect(series).to_contain_text("K1-000102")
    p.click("#series-edit-KASSA1")
    p.fill("#series-next-KASSA1", "99")
    p.click("#series-save-KASSA1")
    expect(series).to_contain_text("suurem kui viimane")
    p.fill("#series-prefix-KASSA1", "K2")
    p.fill("#series-next-KASSA1", "200")
    p.click("#series-save-KASSA1")
    expect(p.locator('#series-list [data-register="KASSA1"]')).to_contain_text("K2-000200")
    third = sale(srv, "TEE", 1)
    assert third["receipt_label"] == "K2-000200"
    p.click("#series-journal-KASSA1")
    expect(p.locator('#series-list [data-register="KASSA1"]')).to_contain_text("Päevik korras")

    # Read back from the server after a reload.
    p.reload()
    p.click("#office-tab-invoices")
    expect(p.locator("#invoice-log li")).to_have_count(3)
    expect(p.locator("#invoice-log")).to_contain_text("K2-000200")
    expect(p.locator("#invoice-log")).to_contain_text("Arve K1-000100")
