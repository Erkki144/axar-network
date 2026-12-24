"""Goods arrive with a delivery note, the invoice comes later (24.12). Goods enter stock once; the
invoice only corrects their cost. 10 kg at € 50,00 on the note, € 55,00 on the invoice."""

from __future__ import annotations

import httpx
from playwright.sync_api import expect

from test_exact_quantity_ui import MGR, get
from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)

KG = 1_000_000


def note(p, no, net, qty="10", new=True):
    p.click("#new-note")
    expect(p.locator(".inv-form .section-label").first).to_have_text("Uus saateleht")
    line = p.locator(".inv-line").first
    if new:
        p.select_option("#inv-supplier", "new")
        p.fill("#inv-new-supplier", "Talu OÜ")
        line.locator(".inv-item").select_option("new")
        line.locator(".inv-new-item").fill("Kartul")
    else:
        p.select_option("#inv-supplier", label="Talu OÜ")
        line.locator(".inv-item").select_option(label="Kartul (kg)")
    p.fill("#inv-no", no)
    line.locator(".inv-qty").fill(qty)
    line.locator(".inv-net").fill(net)


def row(p, no):
    return p.locator(f"tr[data-doc='{no}']").first


def balance(srv):
    [x] = get(srv, "stock")
    return x["qty_micro"], x["value_cents"]


def test_an_invoice_for_a_delivery_note_changes_the_cost_not_the_quantity(page):  # noqa: F811
    p = page
    open_inventory(p)
    note(p, "SL-1", "50,00")
    p.fill("#inv-freight", "2,00")
    p.click("#inv-save")
    expect(row(p, "SL-1")).to_contain_text("saateleht · arve puudub")
    expect(row(p, "SL-1").locator(".inv-from-note")).to_have_count(0)     # a draft has nothing in stock yet
    row(p, "SL-1").locator(".inv-edit").click()                           # corrected, it stays a delivery note
    p.locator(".inv-line .inv-net").fill("48,00")
    p.click("#inv-save")
    row(p, "SL-1").locator(".inv-post").click()
    expect(row(p, "SL-1")).to_contain_text("Kinnitatud")
    assert balance(p.srv) == (10 * KG, 5000)

    row(p, "SL-1").locator(".inv-from-note").click()
    expect(p.locator(".inv-form .section-label").first).to_have_text("Arve saatelehele SL-1")
    line = p.locator(".inv-line")
    expect(line).to_have_count(1)
    for sel in (".inv-item", ".inv-qty", ".inv-unit"):
        expect(line.locator(sel)).to_be_disabled()                        # what came is a fact
    expect(p.locator("#inv-supplier")).to_be_disabled()
    expect(p.locator("#inv-freight")).to_have_value("2,00")
    expect(p.locator("#inv-add-line")).to_have_count(0)
    p.fill("#inv-no", "ARVE-1")
    line.locator(".inv-net").fill("53,00")
    p.click("#inv-save")
    inv = row(p, "ARVE-1")
    expect(inv).to_contain_text("arve saatelehele SL-1")
    expect(row(p, "SL-1")).to_contain_text("saateleht · arve ARVE-1")
    expect(row(p, "SL-1").locator(".inv-from-note")).to_have_count(0)     # one note, one invoice
    inv.locator(".inv-edit").click()                                      # corrected, it keeps the link
    expect(p.locator(".inv-line .inv-qty")).to_be_disabled()
    p.click("#inv-save")
    expect(row(p, "ARVE-1")).to_contain_text("arve saatelehele SL-1")
    expect(row(p, "ARVE-1").locator(".inv-post")).to_have_text("Kinnita arve")
    row(p, "ARVE-1").locator(".inv-post").click()
    expect(row(p, "ARVE-1")).to_contain_text("Kinnitatud")
    assert balance(p.srv) == (10 * KG, 5500)


def test_a_note_without_prices_gets_its_cost_from_the_invoice(page):  # noqa: F811
    p = page
    open_inventory(p)
    note(p, "SL-2", "")
    p.click("#inv-save")
    expect(p.locator(".inv-form .dialog-error")).to_contain_text("netosumma")   # never silently free
    p.locator(".inv-line .inv-net").fill("0")
    p.click("#inv-save")
    row(p, "SL-2").locator(".inv-post").click()
    expect(row(p, "SL-2")).to_contain_text("Kinnitatud")
    assert balance(p.srv) == (10 * KG, 0)
    row(p, "SL-2").locator(".inv-from-note").click()
    p.fill("#inv-no", "ARVE-2")
    p.locator(".inv-line .inv-net").fill("55,00")
    p.click("#inv-save")
    row(p, "ARVE-2").locator(".inv-post").click()
    expect(row(p, "ARVE-2")).to_contain_text("Kinnitatud")
    assert balance(p.srv) == (10 * KG, 5500)


def test_the_invoice_takes_what_really_arrived(page):  # noqa: F811
    """10 kg on paper, 8 kg arrived: the invoice starts from 8 kg and what they cost."""
    p = page
    open_inventory(p)
    note(p, "SL-3", "50,00")
    p.check("#inv-review")
    p.click("#inv-save")
    expect(row(p, "SL-3")).to_contain_text("Mustand")
    doc = get(p.srv, "documents")[0]["id"]
    r = httpx.post(f"{p.srv.base}/api/v1/inventory/documents/{doc}/lines/1/check", headers=MGR,
                   json={"status": "short", "received_qty_micro": 8 * KG})
    assert r.status_code == 200, r.text
    p.locator('[data-tab="invoices"]').click()
    row(p, "SL-3").locator(".inv-post").click()
    expect(row(p, "SL-3")).to_contain_text("Kinnitatud")
    row(p, "SL-3").locator(".inv-from-note").click()
    expect(p.locator(".inv-line .inv-qty")).to_have_value("8")
    expect(p.locator(".inv-line .inv-net")).to_have_value("40,00")
    p.fill("#inv-no", "ARVE-3")
    p.click("#inv-save")
    row(p, "ARVE-3").locator(".inv-post").click()
    expect(row(p, "ARVE-3")).to_contain_text("Kinnitatud")
    assert balance(p.srv) == (8 * KG, 4000)
