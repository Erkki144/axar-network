"""#60 ahel TOODE → RETSEPT → OST → LADU → TOOTMINE → MÜÜK → OMAHIND → RAAMATUPIDAMINE, as a real bistro
lives it, in the browser, from an EMPTY install with real identities (owner password + TOTP, a second
office user for the four-eyes price check, PIN tills on an enrolled device), in-process event worker.

Morning (office, owner Mari)
  invoice T-1 Talu OÜ: Kartul, 2 x "Kott 25 kg" (pack made on the line)   50 kg  € 40.00  -> € 0.80/kg
  invoice J-1 Joogid OÜ: Cola pudel, 1 x "Kast 24 tk"                     24 tk  € 19.20  -> € 0.80/tk
  prep: Supipõhi, batch = 4 kg Kartul -> 5 l (€ 0.64/l); 2 batches        Kartul −8 kg €6.40, Supipõhi +10 l €6.40
  menu: Kartulisupp 6,20 = 0,25 l Supipõhi (€ 0.16); Cola 0,5 l 2,50 = 1 Cola pudel from stock
Service (till, cashier Kati; manager Mart approves)
  #1 cash: 3 x supp + 3 x cola, one cola taken off before paying -> 3 x 6,20 + 2 x 2,50 = 23,60
  #2 card: 3 x cola                                               -> 7,50
  refund from #1: 1 sealed cola back on the shelf (restock), Mart's PIN -> −2,50 cash
Afternoon (office, Mart)
  write-off: 1 Cola pudel broken (expense € 0.80, not cost of goods sold)
  stocktake starts; while counting, the till sells #3 cash 1 x supp (6,20). Counted at the start:
  Kartul 42,5 kg (book 42: gain 0,5 kg = € 0.40), Supipõhi 9,25 l (book 9,25: no difference),
  Cola 18 tk (book 19: loss € 0.80). The soup sold during the count is NOT a difference.
Evening: drawer close and the independent check
  cash in drawer 50,00 + 23,60 + 6,20 − 2,50 = 77,30
  stock  Kartul 42,5 kg € 34.00 · Supipõhi 9 l € 5.76 · Cola 18 tk € 14.40 (total € 54.16)
  value bridge 40.00 + 19.20 − COGS 3.84 − write-off 0.80 − count loss 0.80 + gain 0.40 = 54.16
  COGS 4 soups x 0.16 + 5 colas x 0.80 − 1 restocked x 0.80 = 3.84
"""

from __future__ import annotations

import contextlib
import os
import time
import uuid

import httpx
from playwright.sync_api import expect

from conftest import Server
from test_cashier_ui import add, drawer_action, open_drawer, pay, wait_quote
from test_golden_journey_ui import CODE, KEY, MART_PW, OWNER_PW, _new_product, _new_staff, _office_login, _page
from test_server_auth import login


def _invoice_in_packs(office, doc_no, supplier, item, kind, uom, pack, size, count, net, hint):
    office.locator('[data-tab="invoices"]').click()
    office.click("#new-invoice")
    if office.locator("#inv-supplier option", has_text=supplier).count():
        office.select_option("#inv-supplier", label=supplier)
    else:
        office.select_option("#inv-supplier", "new")
        office.fill("#inv-new-supplier", supplier)
    office.fill("#inv-no", doc_no)
    line = office.locator(".inv-line").first
    line.locator(".inv-item").select_option("new")
    line.locator(".inv-new-item").fill(item)
    line.locator(".inv-new-kind").select_option(kind)
    line.locator(".inv-new-uom").select_option(uom)
    line.locator(".inv-unit").select_option("new-pack")
    line.locator(".inv-new-pack").fill(pack)
    line.locator(".inv-new-pack-size").fill(size)
    line.locator(".inv-qty").fill(count)
    expect(line.locator(".inv-qty-hint")).to_have_text(hint)
    line.locator(".inv-net").fill(net)
    office.click("#inv-save")
    office.locator(f"tr[data-doc='{doc_no}'] .inv-post").click()
    expect(office.locator(f"tr[data-doc='{doc_no}']")).to_contain_text("Kinnitatud")


def _api(srv, tenant, user, pw, secret):
    tok = httpx.post(f"{srv.base}/api/v1/auth/login", json={
        "tenant_id": tenant, "login": user, "password": pw,
        "totp": auth_code(secret, 1)}).json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def auth_code(secret, ahead=0):
    from axar_pos import auth
    return auth.totp_at(secret, int(time.time()) // 30 + ahead)


APP_ROLE_PASSWORD = "axar_app_test_only"   # test-only role, same as tests/conftest.py


@contextlib.contextmanager
def _database():
    """SQLite by default; with AXAR_TEST_PG a fresh PostgreSQL database where the server runs as the
    RLS-bound role axar_app and migrates as the owner, as in production."""
    base = os.environ.get("AXAR_TEST_PG")
    if not base:
        yield {}
        return
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    name = f"axar_e2e_{uuid.uuid4().hex[:12]}"
    admin = create_engine(f"{base}/postgres", isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        if c.scalar(text("SELECT 1 FROM pg_roles WHERE rolname = 'axar_app'")) is None:
            c.execute(text(f"CREATE ROLE axar_app LOGIN PASSWORD '{APP_ROLE_PASSWORD}'"))
        c.execute(text(f'CREATE DATABASE "{name}"'))
    owner = f"{base}/{name}"
    app = make_url(owner).set(username="axar_app", password=APP_ROLE_PASSWORD).render_as_string(hide_password=False)
    try:
        yield {"AXAR_POS_DATABASE_URL": app, "AXAR_POS_ADMIN_DATABASE_URL": owner}
        eng = create_engine(owner)
        with eng.connect() as c:   # proof the day really ran on this PostgreSQL database
            assert c.scalar(text("SELECT count(*) FROM item_packs")) == 2
        eng.dispose()
    finally:
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def test_a_bistro_day_from_packs_to_books(browser, tmp_path):
    with _database() as db:
        _bistro_day(browser, tmp_path, db)


def _bistro_day(browser, tmp_path, db):
    srv = Server(tmp_path, {"AXAR_POS_DEMO_IDENTITY": None, "AXAR_POS_SEED_DEMO": None,
                            "AXAR_POS_SECRET_KEY": KEY, "AXAR_POS_SETUP_CODE": CODE,
                            "AXAR_POS_INPROCESS_WORKER": "1", **db})
    errors: list[str] = []
    try:
        # ------------------------------------------------------------ setup, people, device
        office = _page(browser, errors)
        office.goto(f"{srv.base}/")
        for sel, value in (("#setup-code", CODE), ("#setup-company", "Bistroo Kask OÜ"),
                           ("#setup-location", "Kesklinn"), ("#setup-tills", "Kassa 1"),
                           ("#setup-owner", "Mari Kask"), ("#setup-login", "mari"),
                           ("#setup-password", OWNER_PW), ("#setup-password2", OWNER_PW)):
            office.fill(sel, value)
        office.click("#setup-submit")
        owner_secret = office.locator("#setup-totp-secret").inner_text().replace(" ", "")
        tenant = office.locator("#setup-open-office").get_attribute("href").split("tenant=")[1]
        _office_login(office, srv.base, tenant, "mari", OWNER_PW, owner_secret)
        mart_pin = _new_staff(office, "Mart", "manager", everywhere=True)
        kati_pin = _new_staff(office, "Kati", "cashier")
        office.locator("#staff-list li", has_text="Mart").locator(".staff-office-access").click()
        office.fill("#staff-access-login", "mart")
        office.fill("#staff-access-password", MART_PW)
        office.fill("#staff-access-password2", MART_PW)
        office.click("#staff-access-save")
        mart_secret = office.locator("#staff-totp-value").inner_text().replace(" ", "")
        office.click("#staff-totp-hide")
        office.click("#office-tab-devices")
        office.click("#device-create summary")
        office.fill("#device-new-name", "Leti tahvel")
        opt = office.locator("#device-new-register option", has_text="Kassa 1")
        office.select_option("#device-new-register", value=opt.get_attribute("value"))
        office.click("#device-new-save")
        device_code = office.locator("#device-code-value").inner_text()

        # ------------------------------------------------------------ menu and the four-eyes price check
        _new_product(office, "SUPP", "Kartulisupp", "6,20", "kitchen")
        _new_product(office, "COLA", "Cola 0,5 l", "2,50", "bar")
        mart = _page(browser, errors)
        _office_login(mart, srv.base, tenant, "mart", MART_PW, mart_secret)
        mart.click("#office-tab-catalog")
        pending = mart.locator("#cat-pending li[data-version]")
        expect(pending).to_have_count(2)
        for left in (1, 0):                       # the next click must not meet the row just approved
            pending.first.locator(".cat-approve").click()
            expect(pending).to_have_count(left)

        # ------------------------------------------------------------ morning: goods arrive in packs
        office.click('[data-tab="invoices"]')
        _invoice_in_packs(office, "T-1", "Talu OÜ", "Kartul", "ingredient", "kg", "Kott 25 kg", "25", "2",
                          "40,00", "= 50 kg")
        _invoice_in_packs(office, "J-1", "Joogid OÜ", "Cola pudel", "resale", "pcs", "Kast 24 tk", "24", "1",
                          "19,20", "= 24 tk")

        # ------------------------------------------------------------ prep: soup base in batches
        office.locator('[data-tab="production"]').click()
        office.select_option("#prod-item", "new")
        office.fill("#prod-new-name", "Supipõhi")
        office.select_option("#prod-new-uom", "l")
        office.click("#prod-new-save")
        row = office.locator("#prod-lines .recipe-line").first
        row.locator(".inv-item").select_option(label="Kartul (kg)")
        row.locator(".inv-qty").fill("4")
        office.click("#prod-recipe-save")
        office.fill("#prod-yield", "5")
        expect(office.locator("#prod-unit-cost")).to_have_text("0,64 €/l")      # server: 4 x 0,80 / 5
        office.click("#prod-recipe-save")
        expect(office.locator("#prod-editor")).to_contain_text("Kehtiv versioon 1")
        office.fill("#prod-batches", "2")
        office.click("#prod-go")
        expect(office.locator("#inv-body")).to_contain_text("Toodetud 10 l Supipõhi")

        # ------------------------------------------------------------ menu meets stock
        office.locator('[data-tab="recipes"]').click()
        office.locator("button.inv-offer[data-offer='Kartulisupp']").click()
        rl = office.locator(".recipe-line").first
        rl.locator(".inv-item").select_option(label="Supipõhi (l)")
        rl.locator(".inv-qty").fill("250")                                         # ml: the default in a portion
        office.click("#recipe-save")
        expect(office.locator("#recipe-editor")).to_contain_text("Kehtiv versioon 1")
        office.locator(".inv-offer[data-offer='Cola 0,5 l']").click()
        office.select_option("#link-item", label="Cola pudel")
        office.click("#link-save")
        expect(office.locator(".inv-offer[data-offer='Cola 0,5 l']")).to_contain_text("laokaup")

        # ------------------------------------------------------------ service
        till = _page(browser, errors, 1024, 768)
        till.goto(f"{srv.base}/one/")
        till.fill("#enroll-code", device_code)
        till.click("#enroll-submit")
        login(till, "Kati", kati_pin)
        open_drawer(till)
        add(till, "Kartulisupp", 3)
        add(till, "Cola 0,5 l", 3)
        wait_quote(till)
        till.locator('#basket-items button[aria-label="Vähenda: Cola 0,5 l"]').click()   # guest changed their mind
        pay(till, "25,00")
        expect(till.locator("#change-due")).to_have_text("Tagasi 1,40 €")
        till.click("#next-customer")
        add(till, "Cola 0,5 l", 3)
        wait_quote(till)
        till.click("#card-button")
        expect(till.locator("#bill-confirm")).to_have_text("Saada terminali 7,50 €")
        till.click("#bill-confirm")
        till.click("#next-customer")
        till.click('[data-mode="manager"]')
        till.locator("#sales-list button", has_text="Tagasta").last.click()          # the first sale (cash)
        till.locator('button[aria-label="Tagasta veel: Cola 0,5 l"]').click()
        till.fill("#refund-reason", "pudel avamata")
        till.locator(".refund-disposition").select_option("restock")
        till.fill("#approver-pin", mart_pin)
        till.click("#confirm-refund")
        expect(till.locator("#refund-paid")).to_have_text("Välja 2,50 €")
        till.keyboard.press("Escape")
        till.click('[data-mode="express"]')                                      # back to selling

        # ------------------------------------------------------------ afternoon: breakage and the stocktake
        mart.on("dialog", lambda d: d.accept())                                  # "Kinnita inventuur?" -> yes
        mart.click('[data-tab="invoices"]')
        mart.click('[data-tab="writeoffs"]')
        mart.select_option("#wo-item", label="Cola pudel (tk)")
        mart.select_option("#wo-reason", value="damaged")
        mart.fill("#wo-qty", "1")
        mart.click("#wo-save")
        expect(mart.locator("#inv-body")).to_contain_text("Maha kantud: Cola pudel 1 tk")
        mart.click('[data-tab="counts"]')
        mart.fill("#cnt-note", "päeva lõpp")
        mart.click("#cnt-new")
        expect(mart.locator(".inv-count-lines")).to_be_visible()
        for name, counted in (("Kartul", "42,5"), ("Supipõhi", "9,25"), ("Cola pudel", "18")):
            mart.locator(f".inv-count-lines tr[data-item]:has(:text-is('{name}')) .cnt-qty").fill(counted)
        mart.locator(".cnt-qty").last.press("Tab")
        expect(mart.locator("#cnt-saved")).to_have_text("Kõik loetu on salvestatud.")
        # the kitchen keeps selling after its shelf was counted, before the count is confirmed
        add(till, "Kartulisupp")
        pay(till, "6,20")
        till.click("#next-customer")
        mart.uncheck("#cnt-blind")
        expect(mart.locator(".inv-count-lines tr[data-item]:has(:text-is('Supipõhi')) .cnt-diff")).to_contain_text("0")
        mart.click("#cnt-check")
        waits = []
        def slow_post(route):                   # replay the slow CI runner every time (L13)
            time.sleep(1.2)
            route.continue_()
        mart.route("**/api/v1/inventory/counts/*/post", slow_post)
        posted = mart.locator("#inv-body", has_text="Kinnitatud")
        for _ in range(60):                     # posting waits until the soup sold during the count is booked
            if posted.count():
                break
            btn = mart.locator("#cnt-post")
            # CI 18.12 (L13): a slow post finished AFTER the check below; the redrawn, posted count keeps the
            # button disabled for good, and a blind click then waited 30 s for it. Click only an enabled button.
            if btn.count() and btn.is_enabled():
                btn.click()
                waits.append(mart.locator("#cnt-view-msg").inner_text())
            time.sleep(0.5)
        print("post attempts refused while sales were pending:", waits)
        expect(mart.locator("#inv-body")).to_contain_text("Kinnitatud")
        expect(mart.locator("#inv-body")).to_contain_text("puudujääk 0,80")

        # ------------------------------------------------------------ evening: close and check independently
        drawer_action(till, "menu-close-drawer")
        till.fill("#counted-input", "77,30")
        till.click("#close-next")
        till.click("#confirm-close")
        expect(till.locator("#modal-content")).to_contain_text("Kassa suletud")

        h = _api(srv, tenant, "mari", OWNER_PW, owner_secret)
        day = httpx.get(f"{srv.base}/api/v1/reports/daily", headers=h).json()
        assert (day["sale_count"], day["total_cents"], day["refund_total_cents"]) == (3, 3730, 250), day
        assert (day["net_total_cents"], day["net_cash_cents"]) == (3480, 2730), day
        stock = {x["name"]: (x["qty_micro"], x["value_cents"])
                 for x in httpx.get(f"{srv.base}/api/v1/inventory/stock", headers=h).json()}
        assert stock == {"Kartul": (42_500_000, 3400), "Supipõhi": (9_000_000, 576),
                         "Cola pudel": (18_000_000, 1440)}, stock
        assert sum(v for _, v in stock.values()) == 4000 + 1920 - 384 - 80 - 80 + 40
        inv = httpx.get(f"{srv.base}/api/v1/inventory/reconciliation", headers=h).json()
        assert inv["ok"] and inv["cogs_cents"] == 384, inv
        docs = httpx.get(f"{srv.base}/api/v1/inventory/documents", headers=h).json()
        lines = {d["doc_no"]: [(ln["pack_count"], ln["qty_micro"]) for ln in d["lines"]] for d in docs}
        assert lines == {"T-1": [(2, 50_000_000)], "J-1": [(1, 24_000_000)]}, lines   # the paper as written
        for _ in range(50):
            rep = httpx.get(f"{srv.base}/api/v1/admin/reconciliation", headers=h).json()
            checks = {c["check"]: c for c in rep["checks"]}
            if checks["R7.event_pipeline"]["status"] == "ok":
                break
            time.sleep(0.2)
        not_ok = {k: c for k, c in checks.items() if c["status"] != "ok"}
        assert list(not_ok) == ["R8.books_export"], not_ok        # no accounting delivery adapter yet (known)
        assert errors == [], errors
    finally:
        srv.stop()
