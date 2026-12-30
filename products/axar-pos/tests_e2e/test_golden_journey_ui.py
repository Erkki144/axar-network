"""#60 (AION 10.12) golden journey, owner-operated in the browser, from an EMPTY install:
no SQL, no seed data, no command line. Real server identity (password + TOTP office,
PIN tills on an enrolled device), in-process event worker.

  setup → owner office → staff (manager + cashier, PINs; manager gets office access)
  → till device → products (kitchen soup, bar coffee with variants) → four-eyes price
  approval by the second office user → purchase invoice → production batch + variant recipe
  → till: open drawer, cash sale, card sale (terminal simulator) → kitchen ready + handed
  over → refund with another manager's PIN (prepared food: written off) → drawer close
  → blind stock count and invoice CSV → reconciliation and fixed totals.

Expected values, worked out by hand (all prices include 24 % VAT, half-up per line):
  Päevasupp 5,90 (VAT 1,14) · Kohv · kaerapiim 3,00 (VAT 0,58)
  sale 1 cash: 2 × supp + 1 × kaerapiim = 14,80, VAT 2,86
  sale 2 card: 1 × supp                 =  5,90, VAT 1,14
  refund of 1 supp from sale 1 (cash)   = −5,90, VAT −1,14
  net: total 14,80 · VAT 2,86 · cash 50,00 + 14,80 − 5,90 = 58,90 in the drawer
  stock: Kartul 8 kg €40, Kaerajook 3,8 l €9,50, 6 finished portions €6 after the count
  COGS 3 × €1,00 + €0,50 = €3,50 (the refunded soup was written off, not put back)
Accounting: every sale/refund lands in the books export queue (R8); delivery with a
receiver ACK is not in main yet (AXAR CONNECT #8), so R8 waits — asserted, not hidden."""

from __future__ import annotations

import base64
import csv
import time
from decimal import Decimal

import httpx
from playwright.sync_api import expect

from axar_pos import auth
from conftest import Server
from test_cashier_ui import add, drawer_action, open_drawer, pay, wait_quote
from test_server_auth import login

KEY = base64.urlsafe_b64encode(b"g" * 32).decode()   # test-only server key
CODE = "E2E-GOLDEN-4410"                              # test-only setup code
OWNER_PW = "golden-owner-pass-1"
MART_PW = "golden-mart-pass-22"


def _page(browser, errors, width=1280, height=900):
    p = browser.new_context(viewport={"width": width, "height": height}).new_page()
    p.on("pageerror", lambda e: errors.append(str(e)))
    return p


def _office_login(p, base, tenant, user, pw, secret):
    p.goto(f"{base}/office/?tenant={tenant}")
    p.fill("#login-user", user)
    p.fill("#login-password", pw)
    p.fill("#login-totp", auth.totp_at(secret, int(time.time()) // 30))
    p.click("#login-submit")
    expect(p.locator("#office-who")).to_be_visible()


def _new_staff(office, name, role, everywhere=False):
    office.click("#office-tab-staff")
    office.click("#staff-create summary")
    office.fill("#staff-new-name", name)
    office.select_option("#staff-new-role", role)
    if everywhere:
        office.select_option("#staff-new-location", "all")
    office.click("#staff-new-save")
    pin = office.locator("#staff-pin-value").inner_text()
    office.click("#staff-pin-hide")
    return pin


def _new_product(office, sku, name, price, station):
    office.click("#office-tab-catalog")
    office.fill("#new-sku", sku)
    office.fill("#new-name", name)
    office.fill("#new-price", price)
    office.select_option("#new-station", station)
    office.click("#new-submit")
    expect(office.locator("#cat-pending")).to_contain_text(f"{name} · Põhihind: {price} €")


def _invoice(office, doc_no, item, uom, qty, net, new_supplier=False):
    office.locator('[data-tab="invoices"]').click()
    office.click("#new-invoice")
    if new_supplier:
        office.select_option("#inv-supplier", "new")
        office.fill("#inv-new-supplier", "Talu OÜ")
    else:
        office.select_option("#inv-supplier", label="Talu OÜ")
    office.fill("#inv-no", doc_no)
    line = office.locator(".inv-line").first
    line.locator(".inv-item").select_option("new")
    line.locator(".inv-new-item").fill(item)
    line.locator(".inv-new-uom").select_option(uom)
    line.locator(".inv-qty").fill(qty)
    line.locator(".inv-net").fill(net)
    office.click("#inv-save")
    office.locator(f"tr[data-doc='{doc_no}'] .inv-post").click()
    expect(office.locator(f"tr[data-doc='{doc_no}']")).to_contain_text("Kinnitatud")


def _recipe(office, offer, item_label, qty):
    office.locator('[data-tab="recipes"]').click()
    office.locator(f"button.inv-offer[data-offer='{offer}']").click()
    rl = office.locator(".recipe-line").first
    rl.locator(".inv-item").select_option(label=item_label)
    if rl.locator(".recipe-unit").is_visible():                 # goods in pieces have no g / ml
        rl.locator(".recipe-unit").select_option("base")
    rl.locator(".inv-qty").fill(qty)
    office.click("#recipe-save")
    expect(office.locator("#recipe-editor")).to_contain_text("Kehtiv versioon 1")


def _post_count(office):
    """Confirm the count as a person does. The refund seconds ago may not be in stock yet (the
    worker runs every second); the office then refuses and asks to try again in a moment.
    Only that answer is retried: any other error fails here."""
    office.click("#cnt-check")
    post = office.locator("#cnt-post")
    for _ in range(20):
        post.click()
        office.wait_for_function("() => { const b = document.querySelector('#cnt-post'); return !b || !b.disabled; }")
        if post.count() == 0:
            return
        expect(office.locator(".cnt-actions")).to_contain_text("alles laoseisu jõudmas")
        office.wait_for_timeout(500)
    raise AssertionError("the refund did not reach stock in 20 attempts")


def test_owner_runs_a_whole_day_from_an_empty_install(browser, tmp_path):
    srv = Server(tmp_path, {"AXAR_POS_DEMO_IDENTITY": None, "AXAR_POS_SEED_DEMO": None,
                            "AXAR_POS_SECRET_KEY": KEY, "AXAR_POS_SETUP_CODE": CODE,
                            "AXAR_POS_INPROCESS_WORKER": "1"})
    errors: list[str] = []
    try:
        # ---------------------------------------------------------------- 1. setup
        office = _page(browser, errors)
        office.goto(f"{srv.base}/")
        for sel, value in (("#setup-code", CODE), ("#setup-company", "Kohvik Kask OÜ"),
                           ("#setup-location", "Kesklinn"), ("#setup-tills", "Kassa 1"),
                           ("#setup-owner", "Mari Kask"), ("#setup-login", "mari"),
                           ("#setup-password", OWNER_PW), ("#setup-password2", OWNER_PW)):
            office.fill(sel, value)
        office.click("#setup-submit")
        owner_secret = office.locator("#setup-totp-secret").inner_text().replace(" ", "")
        tenant = office.locator("#setup-open-office").get_attribute("href").split("tenant=")[1]
        _office_login(office, srv.base, tenant, "mari", OWNER_PW, owner_secret)
        expect(office.locator("#office-who")).to_contain_text("Mari Kask")

        # ---------------------------------------------------------------- 2. staff
        mart_pin = _new_staff(office, "Mart", "manager", everywhere=True)
        kati_pin = _new_staff(office, "Kati", "cashier")
        assert mart_pin != kati_pin
        mart = office.locator("#staff-list li", has_text="Mart")
        mart.locator(".staff-office-access").click()
        office.fill("#staff-access-login", "mart")
        office.fill("#staff-access-password", MART_PW)
        office.fill("#staff-access-password2", "something-else-1")
        office.click("#staff-access-save")
        expect(office.locator("#staff-list li", has_text="Mart")).to_contain_text("Paroolid ei ühti")
        office.fill("#staff-access-password", MART_PW)
        office.fill("#staff-access-password2", MART_PW)
        office.click("#staff-access-save")
        mart_secret = office.locator("#staff-totp-value").inner_text().replace(" ", "")
        expect(office.locator("#staff-list li", has_text="Mart").locator(".staff-info")).to_contain_text("Kontor: mart")
        office.click("#staff-totp-hide")
        expect(office.locator("#staff-totp-value")).to_have_count(0)                  # shown once

        # ---------------------------------------------------------------- 3. device
        office.click("#office-tab-devices")
        office.click("#device-create summary")
        office.fill("#device-new-name", "Leti tahvel")
        opt = office.locator("#device-new-register option", has_text="Kassa 1")
        expect(opt).to_have_count(1)                                                 # the till setup created
        office.select_option("#device-new-register", value=opt.get_attribute("value"))
        office.click("#device-new-save")
        device_code = office.locator("#device-code-value").inner_text()

        # ---------------------------------------------------------------- 4. products and prices
        _new_product(office, "SUPP", "Päevasupp", "5,90", "kitchen")
        _new_product(office, "KOHV", "Kohv", "2,50", "bar")
        office.click("#office-tab-catalog")                                          # the new product's card gives way to the list
        office.fill("#cat-search", "Kohv")
        office.locator(".cat-open", has_text="Kohv").first.click()
        for label, price in (("tavaline", "2,50"), ("kaerapiim", "3,00")):
            office.fill("#variant-label", label)
            office.fill("#variant-price", price)
            office.click("#variant-add")
            expect(office.locator("#cat-variants")).to_contain_text(f"Variant „{label}“ lisatud")
        office.click("#office-tab-catalog")
        row = office.locator("#cat-pending li[data-version]").first
        row.locator(".cat-approve").click()
        expect(row).to_contain_text("Enda esitatud hinda ei saa kinnitada")         # four eyes

        mart_office = _page(browser, errors)
        _office_login(mart_office, srv.base, tenant, "mart", MART_PW, mart_secret)
        mart_office.click("#office-tab-catalog")
        pending = mart_office.locator("#cat-pending li[data-version]")
        expect(pending).to_have_count(4)                                             # 2 products + 2 variants
        expect(pending.first).to_contain_text("esitas Mari Kask")                    # a name, not an id
        for remaining in (3, 2, 1, 0):
            version = pending.first.get_attribute("data-version")
            assert version
            with mart_office.expect_response(
                lambda r: r.request.method == "POST" and r.url.endswith(f"/prices/{version}/approve")
            ) as approval:
                pending.first.locator(".cat-approve").click()
            assert approval.value.ok, approval.value.text()
            if remaining:
                expect(pending).to_have_count(remaining)
            else:
                expect(mart_office.locator("#cat-pending")).to_contain_text(
                    "Kinnitamist ootavaid hindu pole."
                )
                expect(pending).to_have_count(0)
        mart_office.context.close()

        # ---------------------------------------------------------------- 5. stock and recipes
        office.click('[data-tab="invoices"]')
        _invoice(office, "A-1", "Kartul", "kg", "10", "50,00", new_supplier=True)
        _invoice(office, "A-2", "Kaerajook", "l", "4", "10,00")
        office.click('[data-tab="production"]')
        office.select_option("#prod-item", "new")
        office.fill("#prod-new-name", "Valmis supiportsjon")
        office.click("#prod-new-save")
        office.locator("#prod-lines .inv-item").select_option(label="Kartul (kg)")
        office.locator("#prod-lines .inv-qty").fill("2")
        office.fill("#prod-yield", "10")
        expect(office.locator("#prod-cost")).to_contain_text("10,00 €")
        office.click("#prod-recipe-save")
        office.click("#prod-go")
        expect(office.locator("#inv-body")).to_contain_text("Toodetud 10 tk Valmis supiportsjon")
        office.click('[data-tab="recipes"]')
        office.locator('button.inv-offer[data-offer="Päevasupp"]').click()
        office.select_option("#link-item", label="Valmis supiportsjon")
        office.click("#link-save")
        expect(office.locator("#stock-link")).to_contain_text("Iga müük võtab laost 1 tk: Valmis supiportsjon")
        _recipe(office, "Kohv · kaerapiim", "Kaerajook (l)", "0,2")

        # ---------------------------------------------------------------- 6. till: sell
        till = _page(browser, errors, 1024, 768)
        till.goto(f"{srv.base}/one/")
        expect(till.locator("#auth-title")).to_have_text("Seadme registreerimine")
        till.fill("#enroll-code", device_code)
        till.click("#enroll-submit")
        login(till, "Kati", kati_pin)
        expect(till.locator("#cashier-name")).to_have_text("Kati")
        open_drawer(till)
        add(till, "Päevasupp", 2)
        till.locator('#product-grid button[aria-label^="Lisa ostukorvi: Kohv,"]').click()
        till.locator('.variant-option[data-variant="kaerapiim"]').click()
        pay(till, "20,00")
        expect(till.locator("#change-due")).to_have_text("Tagasi 5,20 €")
        expect(till.locator("#order-number")).to_have_text("#1")
        till.click("#next-customer")
        add(till, "Päevasupp")
        wait_quote(till)
        till.click("#card-button")
        expect(till.locator("#bill-confirm")).to_have_text("Saada terminali 5,90 €")
        till.click("#bill-confirm")
        expect(till.locator("#kitchen-sent")).to_be_visible()
        till.click("#next-customer")

        # ---------------------------------------------------------------- 7. kitchen + handover (manager)
        till.click("#lock-button")
        login(till, "Mart", mart_pin)
        till.click('[data-mode="kitchen"]')
        card = till.locator('.ticket[data-ticket="1"]')
        card.locator(".ticket-ready").click()
        card.locator(".ticket-served").click()
        expect(card).to_contain_text("VÄLJA ANTUD")
        till.click("#lock-button")

        # ---------------------------------------------------------------- 8. refund (another manager's PIN)
        login(till, "Kati", kati_pin)
        till.click('[data-mode="manager"]')
        till.locator("#sales-list button", has_text="Tagasta").last.click()          # the first sale (cash)
        till.locator('button[aria-label="Tagasta veel: Päevasupp"]').click()
        till.fill("#refund-reason", "klient ei soovinud")
        till.locator(".refund-disposition").select_option("waste")
        till.fill("#approver-pin", mart_pin)
        till.click("#confirm-refund")
        expect(till.locator("#refund-paid")).to_have_text("Välja 5,90 €")

        # ---------------------------------------------------------------- 9. close the drawer
        till.keyboard.press("Escape")
        till.reload()
        drawer_action(till, "menu-close-drawer")
        till.fill("#counted-input", "58,90")
        till.click("#close-next")
        till.click("#confirm-close")
        expect(till.locator("#modal-content")).to_contain_text("Kassa suletud")

        # ---------------------------------------------------------------- 10. blind count and accounting CSV
        # The production batch yielded 10 portions; three were sold (the
        # refunded serving was written off). Only six are physically left.
        office.click('[data-tab="invoices"]')
        office.click('[data-tab="counts"]')
        office.fill("#cnt-note", "Vahetuse lõpu inventuur")
        office.click("#cnt-new")
        lines = office.locator(".inv-count-lines")
        expect(lines).to_be_visible()
        expect(lines.locator("thead")).not_to_contain_text("Arvel")
        portion = lines.locator("tbody tr", has_text="Valmis supiportsjon")
        portion.locator(".cnt-qty").fill("6")
        portion.locator(".cnt-qty").press("Tab")
        expect(office.locator("#cnt-saved")).to_have_text("Kõik loetu on salvestatud.")
        office.uncheck("#cnt-blind")
        expect(portion.locator(".cnt-diff")).to_contain_text("−1 tk")
        # The draft preview already displays the same €1 shortage. Do not let
        # that preview stand in for the committed count on a slow/failed request.
        summary = office.locator("#inv-body .cnt-summary")
        heading = office.locator("#inv-body .section-label")
        expect(summary).to_contain_text("puudujääk 1,00")
        expect(heading).to_contain_text("Pooleli")
        _post_count(office)
        expect(heading).to_contain_text("Kinnitatud")
        expect(summary).to_contain_text("puudujääk 1,00")

        office.click("#office-tab-today")
        office.click("#office-tab-invoices")
        expect(office.locator("#invoice-log > li")).to_have_count(2)
        refunded = office.locator("#invoice-log > li", has_text="Osaliselt tagastatud")
        refunded.get_by_role("button", name="Ava arve").click()
        refunded.get_by_role("button", name="Näita laokandeid").click()
        movements = refunded.locator(".invoice-stock li")
        expect(movements).to_have_count(2)
        soup_move = movements.filter(has_text="Valmis supiportsjon")
        expect(soup_move).to_contain_text("Kesklinn ladu")
        expect(soup_move).to_contain_text("−2 tk")
        expect(soup_move).to_contain_text("müüdud kauba kulu 2,00 €")
        expect(movements.filter(has_text="Kaerajook")).to_contain_text("müüdud kauba kulu 0,50 €")
        proof = refunded.locator(".invoice-stock-proof")
        expect(proof).to_contain_text("Müük · Kontrollitud laokanded: 2,50 €")
        expect(proof).to_contain_text("Tagastus · Kontrollitud laokanded: 0,00 €")
        expect(proof).to_contain_text("mitte raamatupidamise vastuvõtukinnitus")
        refunded.get_by_role("button", name="Peida laokanded").click()
        expect(soup_move).to_be_hidden()
        with office.expect_download() as downloaded:
            office.click("#invoices-csv")
        with open(downloaded.value.path(), encoding="utf-8-sig", newline="") as file:
            csv_rows = list(csv.DictReader(file, delimiter=";"))
        assert [row["Dokument"] for row in csv_rows].count("Arve") == 2 and len(csv_rows) == 3

        def cents(value):
            return int(Decimal(value.replace(",", ".")) * 100)

        assert sum(cents(row["Kokku €"]) for row in csv_rows if row["Dokument"] == "Arve") == 2070
        assert sum(cents(row["Kokku €"]) for row in csv_rows if row["Dokument"] == "Kreeditarve") == -590

        # ---------------------------------------------------------------- 11. independent check
        tok = httpx.post(f"{srv.base}/api/v1/auth/login", json={
            "tenant_id": tenant, "login": "mari", "password": OWNER_PW,
            "totp": auth.totp_at(owner_secret, int(time.time()) // 30 + 1)}).json()["token"]
        h = {"Authorization": f"Bearer {tok}"}
        day = httpx.get(f"{srv.base}/api/v1/reports/daily", headers=h).json()
        assert (day["sale_count"], day["total_cents"], day["refund_total_cents"]) == (2, 2070, 590), day
        assert (day["net_total_cents"], day["net_vat_cents"], day["net_cash_cents"]) == (1480, 286, 890), day
        assert [sum(cents(row[k]) for row in csv_rows) for k in ("Kokku €", "Käibemaks €")] == [1480, 286]   # F76
        stock = {x["name"]: (x["qty_micro"], x["value_cents"])
                 for x in httpx.get(f"{srv.base}/api/v1/inventory/stock", headers=h).json()}
        assert stock["Kartul"] == (8_000_000, 4000), stock
        assert stock["Kaerajook"] == (3_800_000, 950), stock
        assert stock["Valmis supiportsjon"] == (6_000_000, 600), stock
        inv = httpx.get(f"{srv.base}/api/v1/inventory/reconciliation", headers=h).json()
        assert inv["ok"] and inv["cogs_cents"] == 350, inv
        closing_value = sum(stock[name][1] for name in ("Kartul", "Kaerajook", "Valmis supiportsjon"))
        assert closing_value + inv["cogs_cents"] + 100 == 6000  # stock + COGS + 1 EUR count loss
        for _ in range(50):                                                          # worker catches up
            rep = httpx.get(f"{srv.base}/api/v1/admin/reconciliation", headers=h).json()
            checks = {c["check"]: c for c in rep["checks"]}
            if checks["R7.event_pipeline"]["status"] == "ok":
                break
            time.sleep(0.2)
        not_ok = {k: c for k, c in checks.items() if c["status"] != "ok"}
        assert list(not_ok) == ["R8.books_export"], not_ok                          # only the missing ACK
        r8 = str(not_ok["R8.books_export"])
        assert "'export_rows_not_acknowledged': 3" in r8 and "no accounting delivery adapter" in r8, r8
        for k in ("R1.drawer_cash", "R2.sale_totals", "R3.tenders", "R4.refunds", "R5.numbering",
                  "R9.stock_consumption", "R10.stock_ledger", "R11.orders_kitchen", "R14.sale_prices"):
            assert checks[k]["status"] == "ok", (k, checks[k])
        office.click("#office-tab-recon")
        office.click("#recon-run")
        books = office.locator('[data-check="R8.books_export"]')
        expect(books).to_have_class("recon-row warning")
        expect(books).to_contain_text("Raamatupidamise vastuvõtt kinnitamata: 3 kirjet.")
        expect(books).to_contain_text("CSV allalaadimine ei kinnita vastuvõttu.")
        assert errors == [], errors
    finally:
        srv.stop()
