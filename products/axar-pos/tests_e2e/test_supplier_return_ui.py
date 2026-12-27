"""Button audit G8 (14.12): return goods to the supplier from the office.

Found: the server could take goods of a posted receipt back out of stock, but the office had no
button, the return note number was dropped, and the same return sent twice moved the stock twice.
Now: "Tagasta tarnijale" on a posted invoice, the return note number is kept and shown under the
invoice (also after a reload), and a double click takes the goods off the stock once."""

from __future__ import annotations

from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)


def posted_invoice(p, no="A-2001"):
    p.click("#new-invoice")
    p.select_option("#inv-supplier", "new")
    p.fill("#inv-new-supplier", "Talu OÜ")
    p.fill("#inv-no", no)
    line = p.locator(".inv-line").first
    line.locator(".inv-item").select_option("new")
    line.locator(".inv-new-item").fill("Kartul")
    line.locator(".inv-qty").fill("10")
    line.locator(".inv-net").fill("50,00")
    p.click("#inv-save")
    p.locator(f"tr[data-doc='{no}'] .inv-post").click()
    expect(p.locator(f"tr[data-doc='{no}']").first).to_contain_text("Kinnitatud")


def test_return_to_supplier_is_kept_and_taken_off_stock_once(page):  # noqa: F811
    p = page
    open_inventory(p)
    posted_invoice(p)
    p.locator("tr[data-doc='A-2001'] .inv-return").click()
    expect(p.locator("#ret-item")).to_contain_text("saadud 10 kg, tagastatud 0 kg")
    p.fill("#ret-qty", "12")
    p.fill("#ret-no", "TAG-1")
    p.click("#ret-save")
    expect(p.locator("#ret-msg")).to_contain_text("Rohkem kui sellelt arvelt saadi")
    p.fill("#ret-qty", "2")
    p.fill("#ret-no", "")
    p.click("#ret-save")
    expect(p.locator("#ret-msg")).to_contain_text("tagastuslehe number")
    p.fill("#ret-no", "TAG-1")
    p.dblclick("#ret-save")                                       # a double click returns once
    done = p.locator("tr.inv-returned[data-return='TAG-1']")
    expect(done).to_contain_text("Kartul 2 kg, laost välja 10,00 €")
    expect(done).to_have_count(1)
    p.locator('[data-tab="stock"]').click()
    expect(p.locator("tr[data-item]:has(td:text-is('Kartul'))")).to_contain_text("8 kg")
    expect(p.locator("tr[data-item]:has(td:text-is('Kartul'))")).to_contain_text("40,00 €")
    p.locator("tr[data-item]:has(td:text-is('Kartul')) button").click()
    expect(p.locator("tr[data-kind='supplier_return']")).to_have_count(1)
    expect(p.locator("tr[data-kind='supplier_return']")).to_contain_text("Tagastus tarnijale")
    # still there after a reload, and the form counts what already went back
    p.reload()
    expect(p.locator("tr[data-item]:has(td:text-is('Kartul'))")).to_contain_text("8 kg")     # the same view is open again
    p.locator('[data-tab="invoices"]').click()
    expect(p.locator("tr.inv-returned[data-return='TAG-1']")).to_contain_text("TAG-1")
    p.locator("tr[data-doc='A-2001'] .inv-return").click()
    expect(p.locator("#ret-item")).to_contain_text("saadud 10 kg, tagastatud 2 kg")
    # the same number with another quantity is refused and changes nothing
    p.fill("#ret-qty", "1")
    p.fill("#ret-no", "TAG-1")
    p.click("#ret-save")
    expect(p.locator("#ret-msg")).to_contain_text("juba teise kogusega kasutatud")
    p.locator('[data-tab="stock"]').click()
    expect(p.locator("tr[data-item]:has(td:text-is('Kartul'))")).to_contain_text("8 kg")
