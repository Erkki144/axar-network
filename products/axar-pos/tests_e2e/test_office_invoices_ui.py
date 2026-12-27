"""Office invoice log (P1-6): every invoice with its number, filters, detail, credit note,
receipt copy, CSV and per-register numbering in the real browser, read back after reload."""

from __future__ import annotations

import re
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
    expect(p.locator("#invoice-log > li")).to_have_count(1)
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
    expect(detail).to_contain_text("Kreeditarve nr K1-000100/T1")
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
    assert any("K1-000100" in ln and "Osaliselt tagastatud" in ln and "5,00" in ln for ln in lines[1:])
    assert any("K1-000100/T1" in ln and "-2,50" in ln and "Kreeditarve" in ln for ln in lines[1:])   # a row of its own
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


def test_invoice_register_filter_is_scoped_and_error_can_be_retried(office):
    p, srv = office, office.srv
    remote = post(srv, "/api/v1/admin/locations",
                  {"code": "UXTEST", "name": "UX proovikoht"})
    remote_register = post(srv, "/api/v1/admin/registers",
                           {"code": "UXREG", "name": "UX proovikassa", "location_id": remote["id"]})
    first_register = str(registers(srv)["KASSA1"])
    remote_id = str(remote_register["id"])
    open_tab(p)
    reg = p.locator("#invoices-register")
    expect(reg.locator(f'option[value="{first_register}"]')).to_have_count(1)
    expect(reg.locator(f'option[value="{remote_id}"]')).to_have_count(1)

    # Select a register, then another location: incompatible selection is cleared
    # and impossible combinations are no longer offered.
    reg.select_option(first_register)
    expect(p.locator("#invoices-summary")).to_be_visible()
    p.click(f"#place-{remote['id']}")
    expect(p.locator("#invoices-summary")).to_be_visible()
    expect(reg).to_have_value("")
    expect(reg.locator("option")).to_have_count(2)
    expect(reg.locator(f'option[value="{first_register}"]')).to_have_count(0)
    expect(reg.locator(f'option[value="{remote_id}"]')).to_have_count(1)

    # One failed network response should preserve the user's filters and provide
    # a retry, never masquerade previous invoice totals as a successful response.
    pattern = re.compile(r"/api/v1/admin/sales\?")
    p.route(pattern, lambda route: route.fulfill(status=503, content_type="application/json",
                                                 body='{"detail":"Ajutine ühenduse viga"}'))
    reg.select_option(remote_id)
    expect(p.locator("#invoices-retry")).to_be_visible()
    expect(p.locator("#invoices-summary")).to_have_count(0)
    expect(p.locator(f"#place-{remote['id']}")).to_have_attribute("aria-pressed", "true")
    expect(reg).to_have_value(remote_id)
    expect(p.locator("#invoices-csv")).to_have_count(0)
    p.unroute(pattern)
    p.click("#invoices-retry")
    expect(p.locator("#invoices-summary")).to_be_visible()
    expect(reg).to_have_value(remote_id)
    p.click("#invoices-reset")
    expect(p.locator("#invoices-summary")).to_be_visible()
    expect(p.locator("#place-all")).to_have_attribute("aria-pressed", "true")
    expect(reg).to_have_value("")
    expect(reg.locator(f'option[value="{first_register}"]')).to_have_count(1)
    expect(reg.locator(f'option[value="{remote_id}"]')).to_have_count(1)


def test_unique_invoice_opens_immediately_and_receipt_retries_in_place(office):
    p, srv = office, office.srv
    post(srv, "/api/v1/drawer/open",
         {"register_id": registers(srv)["KASSA1"], "opening_float_cents": 5000}, key=False)
    first = sale(srv, "KOHV", 2)
    sale(srv, "KOHV", 1)
    calls = []
    p.on("request", lambda r: calls.append(r.url))
    open_tab(p)
    assert not any(url.endswith("/receipt-series") for url in calls)
    calls.clear()
    p.fill("#invoices-search", str(first["receipt_no"]))
    p.press("#invoices-search", "Enter")
    detail = p.locator(f'[data-detail="{first["id"]}"]')
    expect(detail).to_contain_text("2 × Kohv")
    assert len([u for u in calls if "/admin/locations?" in u or "/admin/sales?" in u]) == 2
    calls.clear()
    pattern = "**/sales/*/receipt.txt"
    p.route(pattern, lambda route: route.fulfill(status=503, content_type="application/json",
                                                 body='{"detail":"Ajutine viga"}'), times=1)
    btn = p.locator(f"#invoice-receipt-btn-{first['receipt_no']}")
    btn.click()
    expect(btn).to_have_text("Proovi uuesti")
    btn.click()
    expect(detail.locator("pre")).to_contain_text("Kohv")
    btn.click()
    expect(detail.locator("pre")).to_be_hidden()
    btn.click()
    expect(detail.locator("pre")).to_be_visible()
    p.click(f"#invoice-open-{first['receipt_no']}")
    expect(detail).to_have_count(0)
    assert len([u for u in calls if u.endswith("/receipt.txt")]) == 2
    assert not any("/admin/sales?" in u or "/admin/locations" in u for u in calls)


def test_invoice_shows_100th_recipe_component_and_direct_line_separately(office):
    p, srv = office, office.srv
    products = {x["sku"]:x["id"] for x in srv.api("/api/v1/products")}
    warehouses = httpx.get(f"{srv.base}/api/v1/inventory/warehouses", headers=MANAGER, timeout=5).json()
    wh = next(w["id"] for w in warehouses if w["is_default"])
    supplier = post(srv,"/api/v1/inventory/suppliers",{"code":"ALIAS100","name":"Proov"},key=False)["id"]
    potato = post(srv,"/api/v1/inventory/items",
                  {"sku":"ALIAS-POT","name":"Proovitooraine","kind":"ingredient","uom":"kg"},key=False)["id"]
    bottle = post(srv,"/api/v1/inventory/items",
                  {"sku":"ALIAS-BOT","name":"Proovipudel","kind":"resale","uom":"pcs"},key=False)["id"]
    doc=post(srv,"/api/v1/inventory/documents",{
        "supplier_id":supplier,"doc_type":"invoice","doc_no":"ALIAS100","doc_date":"2026-01-01",
        "warehouse_id":wh,"freight_cents":0,
        "lines":[{"item_id":potato,"qty_micro":10_000_000,"net_cents":5000,"vat_rate_bp":2400},
                 {"item_id":bottle,"qty_micro":10_000_000,"net_cents":1000,"vat_rate_bp":2400}]},key=False)
    post(srv,f"/api/v1/inventory/documents/{doc['id']}/post",key=False)
    post(srv,"/api/v1/inventory/recipes",{"product_id":products["SUPP"],"valid_from":"2026-01-01",
         "lines":[{"item_id":potato,"qty_micro":10_000} for _ in range(99)]+
                 [{"item_id":bottle,"qty_micro":1_000_000}]},key=False)
    post(srv,"/api/v1/inventory/sell-item",{"product_id":products["VESI"],"item_id":bottle},key=False)
    reg=registers(srv)["KASSA1"]
    post(srv,"/api/v1/drawer/open",{"register_id":reg,"opening_float_cents":5000},key=False)
    sold=post(srv,"/api/v1/sales/cash",{"register_id":reg,"lines":[
        {"product_id":products["SUPP"],"quantity":1},{"product_id":products["VESI"],"quantity":1}],
        "tendered_cents":5000})
    # Wait for the real worker, then use the real invoice view rather than a mock API.
    for _ in range(50):
        trace=httpx.get(f"{srv.base}/api/v1/admin/trace/sales/{sold['id']}",headers=MANAGER,timeout=5).json()
        # both workers are done: the movements and the accounting export row (F60)
        if len(trace.get("stock_movements",[]))==101 and trace["stock_cost_evidence"][0]["status"]!="pending":
            break
        p.wait_for_timeout(100)
    assert len(trace.get("stock_movements",[]))==101
    open_tab(p)
    p.click(f"#invoice-open-{sold['receipt_no']}")
    row=p.locator(f'[data-detail="{sold["id"]}"]')
    row.get_by_role("button",name="Näita laokandeid").click()
    movements=row.locator(".invoice-stock li")
    expect(movements).to_have_count(101)
    expect(row.locator(".invoice-stock")).to_contain_text("Müügirida 1 · koostisosa 100 ·")
    expect(row.locator(".invoice-stock")).to_contain_text("Müügirida 2 · otseladukaup ·")
    expect(row.locator(".invoice-stock-proof")).to_contain_text("Kontrollitud laokanded")


def _pending_proof(office, answers):
    """Open the stock panel of a sale whose trace first answers "pending" ``answers`` times (F60)."""
    p, srv = office, office.srv
    post(srv, "/api/v1/drawer/open", {"register_id": registers(srv)["KASSA1"], "opening_float_cents": 5000}, key=False)
    sold = sale(srv, "KOHV", 1)
    url = f"{srv.base}/api/v1/admin/trace/sales/{sold['id']}"
    for _ in range(100):
        done = httpx.get(url, headers=MANAGER, timeout=5).json()
        if done["stock_cost_evidence"][0]["status"] == "verified_movements":
            break
        p.wait_for_timeout(100)
    assert done["stock_cost_evidence"][0]["status"] == "verified_movements"
    asked = []

    def answer(route):
        asked.append(1)
        kind = answers[len(asked) - 1] if len(asked) <= len(answers) else "done"
        if kind == "down":
            route.abort()
        elif kind == "done":
            route.fulfill(json=done)
        else:
            ev = {**done["stock_cost_evidence"][0], "status": kind, "cogs_cents": None}
            route.fulfill(json={**done, "stock_cost_evidence": [ev]})
    p.route(url, answer)
    open_tab(p)
    p.click(f"#invoice-open-{sold['receipt_no']}")
    row = p.locator(f'[data-detail="{sold["id"]}"]')
    row.get_by_role("button", name="Näita laokandeid").click()
    return p, row, asked


def test_an_open_stock_panel_leaves_pending_by_itself(office):
    p, row, asked = _pending_proof(office, ["pending", "down", "pending"])
    proof = row.locator(".invoice-stock-proof")
    expect(proof).to_contain_text("Laotöötlus ootel")
    expect(proof).to_contain_text("Müük · Kontrollitud laokanded")     # nobody pressed anything
    row.get_by_role("button", name="Peida laokanded").click()
    expect(proof).to_be_hidden()
    p.wait_for_timeout(1500)
    assert len(asked) == 4, "a finished or hidden panel must not keep asking"


def test_a_real_alarm_is_shown_and_not_asked_again(office):
    p, row, asked = _pending_proof(office, ["held"])
    expect(row.locator(".invoice-stock-proof")).to_contain_text("Kaubakulu vajab kontrolli")
    p.wait_for_timeout(1500)
    assert len(asked) == 1
    row.get_by_role("button", name="Värskenda laokandeid").click()
    expect(row.locator(".invoice-stock-proof")).to_contain_text("Kontrollitud laokanded")


def test_a_credit_note_whose_invoice_is_not_listed_is_shown_by_itself(office):
    """F76: sold on one till and refunded on another. The other till's log has the credit note, not the invoice."""
    p, srv = office, office.srv
    tills = registers(srv)
    other = next(code for code in tills if code != "KASSA1")
    for code in ("KASSA1", other):
        post(srv, "/api/v1/drawer/open", {"register_id": tills[code], "opening_float_cents": 5000}, key=False)
    sold = sale(srv, "KOHV", 2)
    post(srv, f"/api/v1/sales/{sold['id']}/refunds", {"register_id": tills[other], "reason": "klient tagastas",
                                                     "lines": [{"line_no": 1, "quantity": 1}]})
    open_tab(p)
    expect(p.locator("#invoice-log > li")).to_have_count(1)
    expect(p.locator("#invoice-other-credits")).to_have_count(0)               # its invoice is in the list
    p.select_option("#invoices-register", str(tills[other]))
    expect(p.locator("#invoice-other-credits li")).to_have_count(1)
    expect(p.locator("#invoice-other-credits")).to_contain_text(f"arve {sold['receipt_label'] or '#' + str(sold['receipt_no'])}")
    expect(p.locator("#invoice-log")).to_have_count(0)
    expect(p.locator("#invoices-summary [data-fig='refunded'] dd")).to_have_text("2,50 € (1)")
