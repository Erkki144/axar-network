"""A mistyped purchase invoice is corrected or removed in the office before it reaches stock (24.12)."""

from __future__ import annotations

import httpx
from playwright.sync_api import expect

from test_exact_quantity_ui import MGR, get
from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_kitchen_units_ui import stock


def test_a_wrong_draft_is_corrected_and_another_one_removed(page):  # noqa: F811
    p = page
    open_inventory(p)
    p.click("#new-invoice")
    p.select_option("#inv-supplier", "new")
    p.fill("#inv-new-supplier", "Talu OÜ")
    p.fill("#inv-no", "V-1")
    p.fill("#inv-date", "2026-03-09")
    p.fill("#inv-freight", "1,05")
    line = p.locator(".inv-line").first
    line.locator(".inv-sup-name").fill("KOHV 1KG")
    line.locator(".inv-item").select_option("new")
    line.locator(".inv-new-item").fill("Kohvioad")
    line.locator(".inv-unit").select_option("new-pack")
    line.locator(".inv-new-pack").fill("Kott 1 kg")
    line.locator(".inv-new-pack-size").fill("1")
    line.locator(".inv-qty").fill("100")                                  # meant 10
    line.locator(".inv-net").fill("150,05")
    line.locator(".inv-vat").select_option("1300")
    line.locator(".inv-nonrec input").check()
    p.click("#inv-add-line")
    second = p.locator(".inv-line").nth(1)
    second.locator(".inv-item").select_option("new")
    second.locator(".inv-new-item").fill("Vanill")
    second.locator(".inv-qty").fill("0,0125")
    second.locator(".inv-net").fill("9,00")
    p.click("#inv-save")
    row = p.locator("tr[data-doc='V-1']").first
    expect(row).to_contain_text("Mustand")

    def content():
        d = next(x for x in get(p.srv, "documents") if x["doc_no"] == "V-1")
        return {k: v for k, v in d.items() if k != "id"}

    before = content()
    row.locator(".inv-edit").click()                                      # opened and saved untouched: the same
    expect(p.locator(".inv-form .section-label").first).to_have_text("Muuda mustandit V-1")
    p.click("#inv-save")
    expect(p.locator("tr[data-doc='V-1']").first).to_contain_text("Mustand")
    assert content() == before

    p.locator("tr[data-doc='V-1'] .inv-edit").click()
    line = p.locator(".inv-line").first
    expect(line.locator(".inv-qty")).to_have_value("100")
    expect(line.locator(".inv-qty-hint")).to_have_text("= 100 kg")
    line.locator(".inv-qty").fill("10")
    p.click("#inv-save")
    expect(p.locator("tr[data-doc='V-1']")).to_have_count(1)
    p.locator("tr[data-doc='V-1'] .inv-post").click()
    row = p.locator("tr[data-doc='V-1']").first
    expect(row).to_contain_text("Kinnitatud")
    expect(row.locator(".inv-edit, .inv-cancel")).to_have_count(0)        # posted: nothing to change here
    assert stock(p.srv) == {"Kohvioad": 10_000_000, "Vanill": 12_500}

    # another draft, entered by mistake
    p.click("#new-invoice")
    p.select_option("#inv-supplier", label="Talu OÜ")
    p.fill("#inv-no", "V-2")
    line = p.locator(".inv-line").first
    line.locator(".inv-item").select_option(label="Kohvioad (kg)")
    line.locator(".inv-qty").fill("1")
    line.locator(".inv-net").fill("15,00")
    p.click("#inv-save")
    p.once("dialog", lambda d: d.dismiss())
    p.locator("tr[data-doc='V-2'] .inv-cancel").click()
    expect(p.locator("tr[data-doc='V-2']")).to_have_count(1)              # said no: it stays
    p.once("dialog", lambda d: d.accept())
    p.locator("tr[data-doc='V-2'] .inv-cancel").click()
    expect(p.locator("tr[data-doc='V-2']")).to_have_count(0)
    p.click("#inv-cancelled")
    gone = p.locator("tr[data-doc^='V-2']")
    expect(gone).to_contain_text("Kustutatud")
    expect(gone.locator(".inv-post, .inv-edit, .inv-cancel")).to_have_count(0)
    expect(p.locator("tr[data-doc^='V-1 (']")).to_have_count(2)           # both earlier versions are kept


def test_a_draft_somebody_else_posted_meanwhile_is_not_overwritten(page):  # noqa: F811
    p = page
    open_inventory(p)
    p.click("#new-invoice")
    p.select_option("#inv-supplier", "new")
    p.fill("#inv-new-supplier", "Talu OÜ")
    p.fill("#inv-no", "V-3")
    line = p.locator(".inv-line").first
    line.locator(".inv-item").select_option("new")
    line.locator(".inv-new-item").fill("Kohvioad")
    line.locator(".inv-qty").fill("2")
    line.locator(".inv-net").fill("30,00")
    p.click("#inv-save")
    p.locator("tr[data-doc='V-3'] .inv-edit").click()
    p.locator(".inv-line .inv-qty").fill("5")
    doc = get(p.srv, "documents")[0]["id"]
    assert httpx.post(f"{p.srv.base}/api/v1/inventory/documents/{doc}/post", headers=MGR).status_code == 200
    p.click("#inv-save")
    expect(p.locator(".inv-form .dialog-error")).to_contain_text("vahepeal muudetud")
    expect(p.locator(".inv-line .inv-qty")).to_have_value("5")            # what was typed is not lost
    assert stock(p.srv) == {"Kohvioad": 2_000_000}
