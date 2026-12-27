"""P1 (#60 product chain) in the browser: buy in packs, let the system do the kilos.

1) Invoice with a NEW item and a NEW pack made on the line ("Kott 25 kg", 4 bags) -> 100 kg.
2) The stock card gets a pack with a barcode and the supplier's own code; bad input is refused.
3) A new invoice filled by scanning: the scan picks item, pack and supplier; scanning the same
   pack again adds one more pack; the supplier code does the same. 3 nets = 30 kg on top.
4) A pack taken out of use is no longer offered on a line.
"""

from __future__ import annotations

import time

import httpx
import pytest
from playwright.sync_api import expect

from conftest import HEADERS
from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_stock_forms_ui import api


def new_invoice(p, no):
    p.locator('[data-tab="invoices"]').click()
    p.click("#new-invoice")
    p.fill("#inv-no", no)


def save_and_post(p, no):
    p.click("#inv-save")
    expect(p.locator(f"tr[data-doc='{no}']")).to_contain_text("Mustand")
    p.locator(f"tr[data-doc='{no}'] .inv-post").click()
    expect(p.locator(f"tr[data-doc='{no}']")).to_contain_text("Kinnitatud")


def other_delivery(srv):
    """Another office user posts a delivery of 1 kg potatoes through the API (a live stock event)."""
    h = {**HEADERS, "X-Role": "manager"}
    item = next(x for x in httpx.get(f"{srv.base}/api/v1/inventory/items", headers=h).json() if x["name"] == "Kartul")
    sup = next(x for x in httpx.get(f"{srv.base}/api/v1/inventory/suppliers", headers=h).json() if x["name"] == "Talu OÜ")
    wh = next(w for w in httpx.get(f"{srv.base}/api/v1/inventory/warehouses", headers=h).json() if w["is_default"])
    d = httpx.post(f"{srv.base}/api/v1/inventory/documents", headers=h, json={
        "supplier_id": sup["id"], "doc_type": "invoice", "doc_no": "API-1", "doc_date": "2026-03-10",
        "warehouse_id": wh["id"], "freight_cents": 0,
        "lines": [{"item_id": item["id"], "qty_micro": 1_000_000, "net_cents": 80, "vat_rate_bp": 2400}]}).json()
    assert httpx.post(f"{srv.base}/api/v1/inventory/documents/{d['id']}/post", headers=h).status_code == 200


def test_buy_in_packs_scan_and_retire(page):
    p = page
    open_inventory(p)
    # 1) new supplier, new item, new pack on the line
    new_invoice(p, "A-2001")
    p.select_option("#inv-supplier", "new")
    p.fill("#inv-new-supplier", "Talu OÜ")
    line = p.locator(".inv-line").first
    line.locator(".inv-item").select_option("new")
    line.locator(".inv-new-item").fill("Kartul")
    line.locator(".inv-unit").select_option("new-pack")
    expect(line.locator(".inv-new-pack-size")).to_have_attribute("placeholder", "Mitu kg on pakis")
    line.locator(".inv-new-pack").fill("Kott 25 kg")
    line.locator(".inv-new-pack-size").fill("25")
    line.locator(".inv-qty").fill("4")
    expect(line.locator(".inv-qty-hint")).to_have_text("= 100 kg")          # live, before saving
    line.locator(".inv-qty").fill("4,5")
    line.locator(".inv-net").fill("200,00")
    p.click("#inv-save")
    expect(p.locator(".inv-form .dialog-error")).to_contain_text("täisarv")   # half a bag is refused, draft kept
    line.locator(".inv-qty").fill("4")
    save_and_post(p, "A-2001")
    p.locator('[data-tab="stock"]').click()
    potato = p.locator("tr[data-item]:has(td:text-is('Kartul'))")
    expect(potato).to_contain_text("100 kg")
    expect(potato).to_contain_text("200,00 €")
    expect(potato).to_contain_text("2,00 €/kg")

    # 2) the stock card: packs and codes
    potato.locator("button").click()
    packs = p.locator("#inv-packs")
    expect(packs.locator("summary")).to_have_text("Pakendid ja koodid (1)")
    packs.locator("summary").click()
    expect(packs.locator("li[data-pack='Kott 25 kg']")).to_contain_text("Kott 25 kg = 25 kg")
    p.fill("#pack-name", "Võrk 10 kg")
    p.fill("#pack-size", "10")
    p.fill("#pack-barcode", "47A")
    p.click("#pack-add")
    expect(packs.locator(".dialog-error")).to_contain_text("ainult numbritest")
    p.fill("#pack-barcode", "4740000000031")
    p.select_option("#pack-supplier", label="Talu OÜ")
    p.fill("#pack-sku", "VORK-10")
    p.click("#pack-add")
    packs = p.locator("#inv-packs")
    expect(packs.locator("summary")).to_have_text("Pakendid ja koodid (2)")
    expect(packs.locator("li[data-pack='Võrk 10 kg']")).to_contain_text("triipkood 4740000000031 · Talu OÜ kood VORK-10")
    p.fill("#pack-name", "Teine võrk")
    p.fill("#pack-size", "10")
    p.fill("#pack-barcode", "4740000000031")
    # meanwhile someone else books stock: the card redraws live, the half-typed form must survive
    # (CI found the form and its message wiped by a late live redraw)
    moves = p.locator("table.inv-card tbody tr")
    before = moves.count()
    other_delivery(p.srv)
    expect(moves).to_have_count(before + 1, timeout=10_000)
    expect(p.locator("#pack-name")).to_have_value("Teine võrk")
    expect(p.locator("#inv-packs")).to_have_attribute("open", "")
    p.click("#pack-add")
    expect(p.locator("#inv-packs .dialog-error")).to_contain_text("juba teisel pakendil")

    # 3) fill an invoice by scanning; no supplier chosen by hand
    new_invoice(p, "A-2002")
    p.fill("#inv-scan", "0000")
    p.press("#inv-scan", "Enter")
    expect(p.locator("#inv-scan-msg")).to_contain_text("ei leitud")
    # a real scanner is faster than the server: three codes arrive while lookups are slow (CI found a
    # lost code here: the field was cleared after the answer, wiping the next code already typed)
    def slow(route):
        time.sleep(0.4)
        route.continue_()
    p.route("**/api/v1/inventory/packs/lookup*", slow)
    for code in ("4740000000031", "4740000000031", "VORK-10"):   # the supplier's code needs the supplier
        p.locator("#inv-scan").press_sequentially(code)          # the first scan sets: order matters
        p.keyboard.press("Enter")
    expect(p.locator("#inv-scan")).to_have_value("")
    expect(p.locator("#inv-scan-msg")).to_contain_text("Kartul: Võrk 10 kg", timeout=10_000)
    expect(p.locator("#inv-supplier option:checked")).to_have_text("Talu OÜ")   # the pack knew its supplier
    line = p.locator(".inv-line").first
    expect(line.locator(".inv-qty")).to_have_value("3", timeout=10_000)
    p.unroute("**/api/v1/inventory/packs/lookup*")
    expect(p.locator(".inv-line")).to_have_count(1)                         # same pack: one line, three nets
    expect(line.locator(".inv-qty")).to_have_value("3")
    expect(line.locator(".inv-qty-hint")).to_have_text("= 30 kg")
    line.locator(".inv-net").fill("30,00")
    save_and_post(p, "A-2002")
    p.locator('[data-tab="stock"]').click()
    p.click("#inv-start-over")                                             # the refused pack was still waiting on its card
    expect(p.locator("tr[data-item]:has(td:text-is('Kartul'))")).to_contain_text("131 kg")
    expect(p.locator("tr[data-item]:has(td:text-is('Kartul'))")).to_contain_text("230,80 €")

    # 4) retire the bag: it is no longer offered on a line, the net still is
    p.locator("tr[data-item]:has(td:text-is('Kartul')) button").click()
    p.locator("#inv-packs summary").click()
    p.locator("#inv-packs li[data-pack='Kott 25 kg'] button").click()
    expect(p.locator("#inv-packs li[data-pack='Kott 25 kg']")).to_contain_text("(ei kasutata)")
    expect(p.locator("#inv-packs summary")).to_have_text("Pakendid ja koodid (1)")
    new_invoice(p, "A-2003")
    line = p.locator(".inv-line").first
    line.locator(".inv-item").select_option(label="Kartul (kg)")
    expect(line.locator(".inv-unit option")).to_have_text(["kg", "Võrk 10 kg (10 kg)", "+ uus pakend…"])


def test_a_pack_saved_during_a_live_redraw_stays_on_the_screen(page):  # noqa: F811
    """CI found it: the redraw had taken the old panel before the save and put it back afterwards. The pack
    was saved, the screen showed a full form and no new pack, so a person would add it twice."""
    p = page
    open_inventory(p)
    new_invoice(p, "A-3001")
    p.select_option("#inv-supplier", "new")
    p.fill("#inv-new-supplier", "Talu OÜ")
    line = p.locator(".inv-line").first
    line.locator(".inv-item").select_option("new")
    line.locator(".inv-new-item").fill("Kartul")
    line.locator(".inv-qty").fill("5")
    line.locator(".inv-net").fill("10,00")
    save_and_post(p, "A-3001")
    p.locator('[data-tab="stock"]').click()
    p.locator("tr[data-item]:has(td:text-is('Kartul')) button").click()
    p.locator("#inv-packs summary").click()
    p.evaluate("""() => { const f = window.fetch; window.held = 0;
        const gate = new Promise((r) => { window.letGo = r; });
        window.fetch = async (u, o) => { const a = await f(u, o);
            if (/\\/items\\/\\d+\\/card/.test(String(u))) { window.held += 1; await gate; } return a; }; }""")
    moves = p.locator("table.inv-card tbody tr")
    before = moves.count()
    other_delivery(p.srv)
    p.wait_for_function("window.held > 0")                                  # the redraw is under way
    p.fill("#pack-name", "Kott 5 kg")
    p.fill("#pack-size", "5")
    p.click("#pack-add")
    saved = p.locator("#inv-packs li[data-pack='Kott 5 kg']")
    expect(saved).to_have_count(1)
    p.evaluate("window.letGo()")
    expect(moves).to_have_count(before + 1, timeout=10_000)                 # the redraw has finished
    expect(saved).to_have_count(1)
    expect(p.locator("#pack-name")).to_have_value("")


@pytest.mark.parametrize("broken", ["before", "after"])
def test_two_new_bags_never_become_two_kilos(page, broken):
    """F113: the list of packs fails around making the new pack; the second save still books 2 bags of 25 kg."""
    p = page
    open_inventory(p)
    new_invoice(p, "A-2050")
    p.select_option("#inv-supplier", "new")
    p.fill("#inv-new-supplier", "Talu OÜ")
    line = p.locator(".inv-line").first
    line.locator(".inv-item").select_option("new")
    line.locator(".inv-new-item").fill("Jahu")
    line.locator(".inv-unit").select_option("new-pack")
    line.locator(".inv-new-pack").fill("Kott 25 kg")
    line.locator(".inv-new-pack-size").fill("25")
    line.locator(".inv-qty").fill("2")
    line.locator(".inv-net").fill("50,00")
    made, failed = [], []

    def answer(route):
        if route.request.method == "POST":
            made.append(1)
        elif not failed and (broken == "before" or made):
            failed.append(1)
            return route.fulfill(status=503, content_type="application/json", body='{"message":"Pakendeid ei saanud lugeda"}')
        return route.continue_()

    p.route("**/api/v1/inventory/items/*/packs", answer)
    p.click("#inv-save")
    row = p.locator("tr[data-doc='A-2050']").first
    if broken == "before":
        expect(p.locator(".inv-form .dialog-error")).to_contain_text("Pakendeid ei saanud lugeda")
        assert not made                                                # nothing half made, and the line is as typed
        expect(line.locator(".inv-unit")).to_have_value("new-pack")
        expect(line.locator(".inv-qty-hint")).to_have_text("= 50 kg")
        p.click("#inv-save")
    expect(row).to_contain_text("Mustand")
    assert len(made) == 1
    saved = next(d for d in api(p, "/api/v1/inventory/documents")[1] if d["doc_no"] == "A-2050")["lines"]
    assert [(x["qty_micro"], x["pack_count"]) for x in saved] == [(50_000_000, 2)]
