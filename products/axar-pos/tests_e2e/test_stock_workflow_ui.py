"""UX gate step 3c (#60, owner 15.12): the stock workflow, end to end, measured.

Real server identity: the owner signs in to the office (password + TOTP), the cashier logs in
at an enrolled till with a PIN only, and the register comes from the server. The in-process
worker books consumption, as in production.

Chain (office 1280x800, till 1024x768):
a purchase invoice from a NEW supplier with a NEW goods item, with a typo in one amount that is
corrected -> "Kinnita ja võta lattu" tapped twice -> a recipe for Päevasupp -> 2 portions sold
at the till -> stock and stock card show the sale -> a second invoice with another new item,
"Salvesta" tapped twice -> posting it while the office is offline fails visibly and one tap
after reconnecting posts it -> goods returned to the supplier (tapped twice).

Every operator action goes through ``Op`` (taps on screen, characters typed). Each step has a
budget, so a regression that adds a tap fails. Hand-worked figures are checked on the server at
the end: one supplier, one item per name, one receipt per invoice, exact quantities and values.
``AXAR_UX_REPORT`` writes the count as JSON, ``AXAR_SHOT_DIR`` saves screenshots.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import httpx
import pytest
from playwright.sync_api import expect

from axar_pos import auth
from conftest import ROOT, Server
from test_cashier_ui import wait_quote
from test_server_auth import KEY, OWNER_PW, _bootstrap

REPORT = os.environ.get("AXAR_UX_REPORT")
SHOTS = os.environ.get("AXAR_SHOT_DIR")

KATI = "4829"   # test-only PIN

# Budget per step: (taps, keys). Lower is better; raise only with a reason in the PR.
# A <select> counts as 2 taps (open, pick); a text field as 1 tap plus the characters typed.
BUDGET = {
    "invoice_new_supplier": (13, 31),  # Uus ostuarve, supplier, name, number, item, name, qty, net, Salvesta;
                                       # then the typo: net again, Salvesta
    "invoice_post": (1, 0),            # Kinnita ja võta lattu (tapped twice by mistake: one tap meant)
    "recipe": (6, 3),                  # Retseptid, Päevasupp, ingredient, quantity, Salvesta
    "till_sale": (4, 0),               # Päevasupp twice, Maksa (exact cash prefilled), Kinnita
    "stock_check": (2, 0),             # Laoseis, Laokaart
    "invoice_existing_supplier": (11, 18),  # Arved, Uus ostuarve, supplier, number, item, name, qty, net, Salvesta
    "post_offline_retry": (2, 0),      # Kinnita (fails offline), Kinnita again (online)
    "supplier_return": (4, 4),         # Tagasta tarnijale, qty, number, Kinnita (tapped twice)
}


class Op:
    """The operator: every action is counted per step (across devices)."""

    def __init__(self):
        self.steps: dict[str, dict] = {}
        self.cur = None

    def step(self, name):
        self.cur = name
        self.steps[name] = {"taps": 0, "keys": 0, "t0": time.perf_counter(), "ms": 0}

    def tap(self, loc):
        loc.click()
        self.steps[self.cur]["taps"] += 1

    def double(self, loc):
        """A nervous double tap: the person meant ONE tap."""
        loc.dblclick()
        self.steps[self.cur]["taps"] += 1

    def type(self, loc, text):
        loc.fill(text)
        self.steps[self.cur]["taps"] += 1
        self.steps[self.cur]["keys"] += len(text)

    def pick(self, loc, **kw):
        loc.select_option(**kw)
        self.steps[self.cur]["taps"] += 2

    def done(self):
        s = self.steps[self.cur]
        s["ms"] = round((time.perf_counter() - s.pop("t0")) * 1000)


def shot(page, name):
    if SHOTS:
        page.screenshot(path=os.path.join(SHOTS, f"stock-{name}.png"))


def owner_token(srv, window):
    totp = auth.totp_at(srv.env["_TOTP"], int(time.time()) // 30 + window)
    r = httpx.post(f"{srv.base}/api/v1/auth/login", json={"tenant_id": "demo", "login": "owner",
                                                          "password": OWNER_PW, "totp": totp})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture
def stock_server(tmp_path):
    srv = Server(tmp_path, {"AXAR_POS_DEMO_IDENTITY": None, "AXAR_POS_SEED_DEMO": None,
                            "AXAR_POS_SECRET_KEY": KEY, "AXAR_POS_INPROCESS_WORKER": "1"},
                 before_start=_bootstrap)
    h = owner_token(srv, 0)
    r = httpx.post(f"{srv.base}/api/v1/admin/staff", headers=h,
                   json={"display_name": "Kati", "pin": KATI, "roles": [{"role": "cashier"}]})
    assert r.status_code == 201, r.text
    regs = [x["id"] for x in httpx.get(f"{srv.base}/api/v1/admin/registers", headers=h).json()]
    g = httpx.put(f"{srv.base}/api/v1/admin/staff/{r.json()['id']}/registers", headers=h, json={"register_ids": regs})
    assert g.status_code == 200, g.text
    srv.owner = h
    yield srv
    srv.stop()


def till_device(browser, srv, errors):
    out = subprocess.run([sys.executable, "-m", "axar_pos.cli", "enroll-code", "--tenant", "demo",
                          "--location", "POOD1", "--register", "KASSA1", "--name", "Kassa 1"],
                         cwd=ROOT, env=srv.env, check=True, capture_output=True, text=True)
    page = browser.new_context(viewport={"width": 1024, "height": 768}).new_page()
    page.on("pageerror", lambda e: errors.append(f"till: {e}"))
    page.goto(f"{srv.base}/one/")
    page.fill("#enroll-code", out.stdout.strip().rsplit(" ", 1)[1])
    page.click("#enroll-submit")
    for k in KATI:
        page.click(f'.pin-key[aria-label="{k}"]')
    page.click('.pin-key[aria-label="Logi sisse"]')
    expect(page.locator("#auth-screen")).to_be_hidden()
    page.click("#open-drawer"); page.click("#confirm-open-drawer")
    expect(page.locator("#drawer-status")).to_contain_text("avatud")
    return page


def office_device(browser, srv, errors):
    page = browser.new_context(viewport={"width": 1280, "height": 800}).new_page()
    page.on("pageerror", lambda e: errors.append(f"office: {e}"))
    page.goto(f"{srv.base}/office/?tenant=demo")
    page.fill("#login-user", "owner")
    page.fill("#login-password", OWNER_PW)
    page.fill("#login-totp", auth.totp_at(srv.env["_TOTP"], int(time.time()) // 30 + 1))  # window 0 was used
    page.click("#login-submit")
    expect(page.locator("#office-who")).to_be_visible()
    page.click("#area-inventory")
    expect(page.locator("#new-invoice")).to_be_visible()
    return page


def get(srv, path):
    r = httpx.get(f"{srv.base}{path}", headers=srv.owner, timeout=5)
    assert r.status_code == 200, r.text
    return r.json()


def test_stock_workflow_end_to_end_within_tap_budget(browser, stock_server):
    srv = stock_server
    errors: list[str] = []
    office = office_device(browser, srv, errors)
    till = till_device(browser, srv, errors)
    posts: list[str] = []
    office.on("request", lambda r: posts.append(r.url.split("/api/v1/inventory/")[1])
              if r.method == "POST" and "/api/v1/inventory/" in r.url and "/preview" not in r.url else None)
    op = Op()

    # -- 1. goods arrive: an invoice from a new supplier with a new item; one amount mistyped ----
    op.step("invoice_new_supplier")
    op.tap(office.locator("#new-invoice"))
    op.pick(office.locator("#inv-supplier"), value="new")
    op.type(office.locator("#inv-new-supplier"), "Talu OÜ")
    op.type(office.locator("#inv-no"), "A-1001")
    line = office.locator(".inv-line").first
    op.pick(line.locator(".inv-item"), value="new")
    op.type(line.locator(".inv-new-item"), "Kartul")
    op.type(line.locator(".inv-qty"), "10")
    op.type(line.locator(".inv-net"), "5O,00")                       # letter O instead of zero
    op.tap(office.locator("#inv-save"))
    expect(office.locator(".inv-form .dialog-error")).to_have_text("Rea netosumma on vigane (nt 50,00).")
    shot(office, "1-typo")
    op.type(line.locator(".inv-net"), "50,00")
    op.tap(office.locator("#inv-save"))
    row = office.locator("tr[data-doc='A-1001']")
    expect(row).to_contain_text("Mustand")                           # before the fix: stuck on
    expect(row).to_contain_text("62,00 €")                           # "a supplier with this code exists"
    op.done()
    shot(office, "2-draft")

    # -- 2. post it; a double tap must take the goods in ONCE ------------------------------------
    op.step("invoice_post")
    op.double(row.locator(".inv-post"))
    expect(row).to_contain_text("Kinnitatud")
    op.done()

    # -- 3. a recipe: Päevasupp uses 0,2 kg potato ------------------------------------------------
    op.step("recipe")
    op.tap(office.locator('[data-tab="recipes"]'))
    op.tap(office.locator("button.inv-offer[data-offer='Päevasupp']"))
    rl = office.locator(".recipe-line").first
    op.pick(rl.locator("select"), label="Kartul (kg)")
    op.type(rl.locator("input"), "0,2")
    expect(office.locator("#cost-per-portion")).to_have_text("1,00 €")
    op.tap(office.locator("#recipe-save"))
    expect(office.locator("#recipe-editor")).to_contain_text("Kehtiv versioon 1")
    op.done()

    # -- 4. the cashier sells 2 portions (PIN-only till, register from the server) -----------------
    op.step("till_sale")
    soup = till.locator('#product-grid button[aria-label^="Lisa ostukorvi: Päevasupp,"]')
    op.tap(soup); op.tap(soup)
    wait_quote(till)
    op.tap(till.locator("#pay-button"))
    expect(till.locator("#tender-input")).to_have_value("11,80")
    op.tap(till.locator("#confirm-payment"))
    expect(till.locator("#change-due")).to_be_visible()
    op.done()

    # -- 5. the office sees the sale on the stock card without doing anything ---------------------
    op.step("stock_check")
    op.tap(office.locator('[data-tab="stock"]'))
    potato = office.locator("tr[data-item^='KARTUL']")
    expect(potato).to_contain_text("9,6 kg", timeout=10_000)
    expect(potato).to_contain_text("48,00 €")
    op.tap(potato.locator("button"))
    expect(office.locator("tr[data-kind='receipt']")).to_have_count(1)        # one posting, not two
    expect(office.locator("tr[data-kind='sale_consumption']")).to_contain_text("2,00 €")
    op.done()
    shot(office, "3-card")

    # -- 6. a second invoice, existing supplier, new item; "Salvesta" tapped twice ----------------
    op.step("invoice_existing_supplier")
    op.tap(office.locator('[data-tab="invoices"]'))
    op.tap(office.locator("#new-invoice"))
    op.pick(office.locator("#inv-supplier"), label="Talu OÜ")
    op.type(office.locator("#inv-no"), "A-1002")
    line = office.locator(".inv-line").first
    op.pick(line.locator(".inv-item"), value="new")
    op.type(line.locator(".inv-new-item"), "Porgand")
    op.type(line.locator(".inv-qty"), "5")
    op.type(line.locator(".inv-net"), "4,00")
    op.double(office.locator("#inv-save"))
    row2 = office.locator("tr[data-doc='A-1002']")
    expect(row2).to_contain_text("Mustand")
    op.done()

    # -- 7. posting while the office is offline: a visible failure, one tap to recover ------------
    op.step("post_offline_retry")
    office.context.set_offline(True)
    op.tap(row2.locator(".inv-post"))
    expect(row2.locator(".pay-state.error, .state-box.error, [class*='error']").first).to_be_visible()
    expect(row2).to_contain_text("Mustand")                                    # nothing was taken in
    shot(office, "4-offline")
    office.context.set_offline(False)
    expect(row2.locator(".inv-post")).to_be_enabled()
    op.tap(row2.locator(".inv-post"))
    expect(row2).to_contain_text("Kinnitatud")
    op.done()

    # -- 8. 2 kg potatoes go back to the supplier (double tap: one return) ------------------------
    op.step("supplier_return")
    op.tap(office.locator("tr[data-doc='A-1001'] .inv-return"))
    op.type(office.locator("#ret-qty"), "2")
    op.type(office.locator("#ret-no"), "T-1")
    op.double(office.locator("#ret-save"))
    expect(office.locator("tr.inv-returned[data-doc='A-1001']")).to_have_count(1)
    expect(office.locator("tr.inv-returned[data-doc='A-1001']")).to_contain_text("2 kg, laost välja 10,00 €")
    op.done()
    shot(office, "5-returned")

    # -- independent check on the server: hand-worked figures, nothing twice ---------------------
    suppliers = [s["name"] for s in get(srv, "/api/v1/inventory/suppliers")]
    assert suppliers.count("Talu OÜ") == 1, suppliers
    items = [i["name"] for i in get(srv, "/api/v1/inventory/items")]
    assert items.count("Kartul") == 1 and items.count("Porgand") == 1, items
    docs = {d["doc_no"]: d for d in get(srv, "/api/v1/inventory/documents")}
    assert sorted(docs) == ["A-1001", "A-1002"], sorted(docs)
    assert all(d["status"] == "posted" for d in docs.values()), docs
    stock = {r["name"]: r for r in get(srv, "/api/v1/inventory/stock")}
    assert stock["Kartul"]["qty_micro"] == 7_600_000, stock["Kartul"]    # 10 − 0,4 sold − 2 returned
    assert stock["Kartul"]["value_cents"] == 3800, stock["Kartul"]       # 7,6 kg × 5,00 €
    assert stock["Porgand"]["qty_micro"] == 5_000_000 and stock["Porgand"]["value_cents"] == 400, stock["Porgand"]
    card = get(srv, f"/api/v1/inventory/items/{stock['Kartul']['item_id']}/card")
    kinds = sorted(m["kind"] for m in card)
    assert kinds == ["receipt", "sale_consumption", "supplier_return"], kinds
    assert sum(m["cogs_cents"] or 0 for m in card) == 200, card                 # 0,4 kg × 5,00 €
    assert sum(p.startswith("suppliers") for p in posts) == 1, posts
    assert sum(p == "items" for p in posts) == 2, posts                         # Kartul, Porgand: once each

    report = dict(op.steps)
    print(json.dumps(report, indent=1))
    if REPORT:
        with open(REPORT, "w", encoding="utf-8") as f:
            json.dump({"viewports": {"office": "1280x800", "till": "1024x768"}, "steps": report, "budget": BUDGET},
                      f, indent=1)
    assert errors == [], errors
    over = {k: (report[k]["taps"], report[k]["keys"], b) for k, b in BUDGET.items()
            if report[k]["taps"] > b[0] or report[k]["keys"] > b[1]}
    assert not over, f"over the tap budget (taps, keys, budget): {over}"
    for p in (office, till):
        p.context.close()


def test_new_item_or_supplier_with_an_existing_name_is_refused_before_anything_is_created(browser, stock_server):
    """Typing a name that already exists as "+ uus" would create a second "Kartul": its stock
    would then be split over two items. The form says so and points to the list instead."""
    srv = stock_server
    errors: list[str] = []
    office = office_device(browser, srv, errors)
    posts: list[str] = []
    office.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    httpx.post(f"{srv.base}/api/v1/inventory/suppliers", headers=srv.owner, json={"code": "TALU", "name": "Talu OÜ"})
    httpx.post(f"{srv.base}/api/v1/inventory/items", headers=srv.owner,
               json={"sku": "KARTUL", "name": "Kartul", "kind": "ingredient", "uom": "kg"})
    office.click('[data-tab="stock"]'); office.click('[data-tab="invoices"]')   # each tab reloads the lists
    office.click("#new-invoice")
    office.select_option("#inv-supplier", "new")
    office.fill("#inv-new-supplier", "talu oü ")
    office.fill("#inv-no", "X-1")
    line = office.locator(".inv-line").first
    line.locator(".inv-item").select_option("new")
    line.locator(".inv-new-item").fill("Kartul")
    line.locator(".inv-qty").fill("1")
    line.locator(".inv-net").fill("1,00")
    office.click("#inv-save")
    expect(office.locator(".inv-form .dialog-error")).to_have_text("Tarnija „Talu OÜ“ on juba olemas – vali see loendist.")
    office.select_option("#inv-supplier", label="Talu OÜ")
    office.click("#inv-save")
    expect(office.locator(".inv-form .dialog-error")).to_have_text("Kaup „Kartul (kg)“ on juba olemas – vali see loendist.")
    assert posts == [], posts                                       # nothing was created on the way
    line.locator(".inv-item").select_option(label="Kartul (kg)")
    office.click("#inv-save")
    expect(office.locator("tr[data-doc='X-1']")).to_contain_text("Mustand")
    assert [i["name"] for i in get(srv, "/api/v1/inventory/items")].count("Kartul") == 1
    assert errors == [], errors
    office.context.close()


def test_double_tap_on_save_creates_a_new_item_once(browser, stock_server):
    """Before: the second tap of a double tap ran the whole save again while the first was still
    creating the new item, so the office ended up with two "Porgand" items (stock split over two)."""
    srv = stock_server
    errors: list[str] = []
    httpx.post(f"{srv.base}/api/v1/inventory/suppliers", headers=srv.owner, json={"code": "TALU", "name": "Talu OÜ"})
    office = office_device(browser, srv, errors)
    office.click('[data-tab="stock"]'); office.click('[data-tab="invoices"]')   # each tab reloads the lists
    office.click("#new-invoice")
    office.select_option("#inv-supplier", label="Talu OÜ")
    office.fill("#inv-no", "A-1002")
    line = office.locator(".inv-line").first
    line.locator(".inv-item").select_option("new")
    line.locator(".inv-new-item").fill("Porgand")
    line.locator(".inv-qty").fill("5")
    line.locator(".inv-net").fill("4,00")
    item_posts: list[str] = []
    office.on("request", lambda r: item_posts.append(r.url)
              if r.method == "POST" and r.url.endswith("/api/v1/inventory/items") else None)
    office.locator("#inv-save").dblclick()
    expect(office.locator("tr[data-doc='A-1002']")).to_contain_text("Mustand")
    # Both taps are handled before the first save can finish, so any second request is already sent.
    assert len(item_posts) == 1, item_posts
    assert [i["name"] for i in get(srv, "/api/v1/inventory/items")] == ["Porgand"]
    assert [d["doc_no"] for d in get(srv, "/api/v1/inventory/documents")] == ["A-1002"]
    assert errors == [], errors
    office.context.close()
