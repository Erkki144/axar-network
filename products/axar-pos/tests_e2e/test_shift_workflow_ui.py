"""UX gate step 3a (#60, owner 15.12): one cashier shift, end to end, measured.

PIN login on an enrolled till (register comes from the server) -> open drawer
-> sale -> combined payment (part cash, rest by card) -> refund approved by
another manager's PIN -> shift close with an exact count. Real server identity.

Every operator action goes through ``Op`` so the test counts what a person
does: ``taps`` (button presses) and ``keys`` (characters typed). Each step has
a budget; a regression that adds a tap fails the test. The count is written
to ``AXAR_UX_REPORT`` (JSON) when that variable is set.

Error points are exercised on the way and must recover without a duplicate
money row: wrong PIN, a double tap on the payment confirmation, a refund
without the approver PIN, and a mistyped cash count.
"""

from __future__ import annotations

import json
import os
import time

import httpx
from playwright.sync_api import expect

from axar_pos import auth
from test_cashier_ui import wait_quote
from test_server_auth import OWNER_PW, auth_server  # noqa: F401  (fixture)

REPORT = os.environ.get("AXAR_UX_REPORT")
SHOTS = os.environ.get("AXAR_SHOT_DIR")

KATI, MART = "4829", "7351"   # test-only PINs created by the auth_server fixture

# Budget per step: (taps, keys). Taps are presses on buttons/keys on screen;
# keys are characters typed into a field. Lower is better; raise only with a
# reason in the PR.
BUDGET = {
    "login": (5, 0),          # 4 PIN keys + "Logi sisse"
    "open_drawer": (2, 0),    # Ava kassa + confirm (float prefilled 50,00)
    "sale_3_items": (3, 0),   # one tap per product
    "pay_cash_then_card": (3, 1),  # Jaga arve, amount "5", Võta sularaha, Saada terminali (rest preselected)
    "next_customer": (1, 0),
    "cash_sale_1_item": (4, 0),  # product, Maksa (exact prefilled), Kinnita, Järgmine klient
    "refund_one_line": (4, 13),  # Haldus, Tagasta…, +, Kinnita; reason (9) + manager PIN (4)
    "close_mistyped_count": (3, 5),   # Kassa, Sulge vahetus, Edasi; count "65,00"
    "close_correct_count": (3, 5),    # recovery: "Paranda loetud summat", retype "55,00", Edasi, Kinnita
                                      # (was 5 taps: close dialog, Kassa, Sulge vahetus, Edasi, Kinnita)
}


class Op:
    """The operator: every action is counted per step."""

    def __init__(self, page):
        self.p = page
        self.steps: dict[str, dict] = {}
        self.cur = None

    def step(self, name):
        self.cur = name
        self.steps[name] = {"taps": 0, "keys": 0, "t0": time.perf_counter(), "ms": 0}

    def tap(self, sel_or_loc):
        loc = self.p.locator(sel_or_loc) if isinstance(sel_or_loc, str) else sel_or_loc
        loc.click()
        self.steps[self.cur]["taps"] += 1

    def type(self, sel, text):
        self.p.fill(sel, text)
        self.steps[self.cur]["keys"] += len(text)

    def pin(self, pin):
        for k in pin:
            self.tap(f'.pin-key[aria-label="{k}"]')
        self.tap('.pin-key[aria-label="Logi sisse"]')

    def done(self):
        s = self.steps[self.cur]
        s["ms"] = round((time.perf_counter() - s.pop("t0")) * 1000)

    def shot(self, name):
        if SHOTS:
            self.p.screenshot(path=os.path.join(SHOTS, f"shift-{name}.png"))


class Owner:
    """Independent check through the API as the owner (not the till session)."""

    def __init__(self, srv):
        self.base = srv.base
        totp = auth.totp_at(srv.env["_TOTP"], int(time.time()) // 30 + 1)   # fixture used the current window
        r = httpx.post(f"{srv.base}/api/v1/auth/login", json={"tenant_id": "demo", "login": "owner",
                                                              "password": OWNER_PW, "totp": totp})
        assert r.status_code == 200, r.text
        self.h = {"Authorization": f"Bearer {r.json()['token']}"}

    def get(self, path):
        r = httpx.get(f"{self.base}{path}", headers=self.h, timeout=5)
        assert r.status_code == 200, (path, r.status_code, r.text)
        return r.json()

    def drawer(self):
        rows = self.get("/api/v1/admin/drawers")["drawers"]
        assert len(rows) == 1, rows
        return rows[0]


def test_cashier_shift_end_to_end_within_tap_budget(browser, auth_server):  # noqa: F811
    srv = auth_server
    ctx = browser.new_context(viewport={"width": 1024, "height": 768})
    page = ctx.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    payments: list[str] = []
    page.on("request", lambda r: payments.append(r.url) if r.method == "POST" and "/payments" in r.url else None)
    page.goto(f"{srv.base}/one/")
    page.fill("#enroll-code", srv.enroll_code())     # one-time device enrolment (office task, not counted)
    page.click("#enroll-submit")
    expect(page.locator("#auth-title")).to_have_text("Sisselogimine")
    op = Op(page)

    # -- error point 1: wrong PIN, then the right one -------------------
    op.step("wrong_pin")
    op.pin("0000")
    expect(page.locator("#auth-content .dialog-error")).to_have_text("Vale PIN.")
    op.done()

    op.step("login")
    op.pin(KATI)
    expect(page.locator("#cashier-name")).to_have_text("Kati")
    expect(page.locator("#register-select")).to_have_count(0)   # register from the device, no picker
    op.done()

    op.step("open_drawer")
    op.tap("#open-drawer")
    expect(page.locator("#float-input")).to_have_value("50,00")
    op.tap("#confirm-open-drawer")
    expect(page.locator("#drawer-status")).to_contain_text("avatud")
    op.done()

    op.step("sale_3_items")
    op.tap('#product-grid button[aria-label^="Lisa ostukorvi: Kohv,"]')
    op.tap('#product-grid button[aria-label^="Lisa ostukorvi: Kohv,"]')
    op.tap('#product-grid button[aria-label^="Lisa ostukorvi: Kaneelisaiake,"]')
    wait_quote(page)
    expect(page.locator("#total")).to_have_text("7,95 €")
    op.done()
    op.shot("1-basket")

    # -- combined payment: 5,00 cash, the rest by card -------------------
    op.step("pay_cash_then_card")
    op.tap("#split-button")
    expect(page.locator("#bill-remaining")).to_have_text("7,95 €")
    expect(page.locator("#method-cash")).to_have_attribute("aria-pressed", "true")
    op.type("#bill-amount", "5")
    expect(page.locator("#bill-tendered")).to_have_value("5,00")
    # error point 2: a double tap on "take cash" must register ONE payment
    page.locator("#bill-confirm").dblclick()
    op.steps["pay_cash_then_card"]["taps"] += 1      # the person meant one tap
    expect(page.locator("#bill-remaining")).to_have_text("2,95 €")
    expect(page.locator("#method-card")).to_have_attribute("aria-pressed", "true")   # rest preselected
    expect(page.locator("#bill-confirm")).to_have_text("Saada terminali 2,95 €")
    op.shot("2-split-rest")
    op.tap("#bill-confirm")
    expect(page.locator("#receipt")).to_contain_text("7,95")
    op.done()
    op.shot("3-receipt")
    assert len(payments) == 2, payments                  # cash once + card once

    op.step("next_customer")
    op.tap("#next-customer")
    expect(page.locator("#basket-count")).to_have_text("0")
    op.done()

    own = Owner(srv)
    assert own.drawer()["expected_cents"] == 5000 + 500               # only the cash part is in the till

    # -- a plain cash sale: exact cash ------------------------------------
    op.step("cash_sale_1_item")
    op.tap('#product-grid button[aria-label^="Lisa ostukorvi: Kohv,"]')
    wait_quote(page)
    op.tap("#pay-button")
    expect(page.locator("#tender-input")).to_have_value("2,50")      # exact amount prefilled
    op.tap("#confirm-payment")
    expect(page.locator("#change-due")).to_have_text("Tagasi 0,00 €")
    op.tap("#next-customer")
    op.done()

    # -- refund ------------------------------------------------------------
    op.step("refund_one_line")
    op.tap('[data-mode="manager"]')
    rows = page.locator("#sales-list tbody tr")
    expect(rows).to_have_count(2)
    # Finding F1 (P1, owner decision): a combined cash+card sale cannot be refunded at the till
    # (server: "only cash sales can be refunded in cash"). The till says so BEFORE anyone types a PIN.
    mixed = rows.filter(has_text="#1")
    expect(mixed.locator(".refund-later")).to_have_text("Tagastus kassast pole võimalik (kaart/ülekanne)")
    expect(mixed.locator("button", has_text="Tagasta")).to_have_count(0)
    op.tap(rows.filter(has_text="#2").locator("button", has_text="Tagasta"))
    op.tap('button[aria-label="Tagasta veel: Kohv"]')
    op.type("#refund-reason", "vale tell")
    # error point 3: without the second manager's PIN nothing can be confirmed
    expect(page.locator("#confirm-refund")).to_be_disabled()
    op.type("#approver-pin", MART)
    op.shot("4-refund")
    op.tap("#confirm-refund")
    expect(page.locator("#refund-paid")).to_contain_text("2,50 €")
    op.done()
    page.keyboard.press("Escape")                                     # closed without "Valmis"
    # Finding F2 (fixed): the shift tiles behind the dialog showed 57,50 € while the top bar said 55,00 €.
    expect(page.locator("#report .stat").first).to_contain_text("55,00 €")
    expect(page.locator("#drawer-status")).to_contain_text("55,00 €")

    # -- close the shift -------------------------------------------------
    expected = own.drawer()["expected_cents"]
    # error point 4: a mistyped count (+10 €) shows the variance before anything is saved,
    # and the cashier corrects it
    op.step("close_mistyped_count")
    op.tap("#drawer-menu")
    op.tap("#menu-close-drawer")
    wrong = expected + 1000
    op.type("#counted-input", f"{wrong // 100},{wrong % 100:02d}")
    op.tap("#close-next")
    expect(page.locator("#modal-content")).to_contain_text("vahe 10,00 €")
    expect(page.locator("#approver-pin")).to_be_visible()             # a variance needs a manager
    op.done()
    op.shot("5-variance")

    op.step("close_correct_count")
    if page.locator("#close-back").count():                           # one tap back, the typed value kept
        op.tap("#close-back")
        expect(page.locator("#counted-input")).to_have_value(f"{wrong // 100},{wrong % 100:02d}")
        expect(page.locator("#counted-input")).to_be_focused()
    else:                                                             # before the fix: close and reopen from the menu
        op.tap("#close-modal")
        op.tap("#drawer-menu")
        op.tap("#menu-close-drawer")
    op.type("#counted-input", f"{expected // 100},{expected % 100:02d}")
    op.tap("#close-next")
    expect(page.locator("#approver-pin")).to_have_count(0)            # exact count: no manager needed
    op.tap("#confirm-close")
    expect(page.locator("#modal-content")).to_contain_text("Kassa suletud")
    expect(page.locator("#modal-content")).to_contain_text("vahe 0,00 €")
    op.done()
    op.shot("5-closed")

    # -- independent ledger check (owner, office realm) --------------------
    day = own.get("/api/v1/reports/daily")
    assert (day["sale_count"], day["total_cents"], day["cash_collected_cents"]) == (2, 1045, 750), day
    assert (day["refund_count"], day["refund_total_cents"], day["cash_refunded_cents"]) == (1, 250, 250), day
    assert (day["net_total_cents"], day["net_cash_cents"]) == (795, 500), day
    shift = own.drawer()
    assert shift["status"] == "closed" and shift["expected_cents"] == 5500, shift
    assert shift["counted_cents"] == 5500 and shift["variance_cents"] == 0, shift

    report = {k: v for k, v in op.steps.items()}
    print(json.dumps(report, indent=1))
    if REPORT:
        with open(REPORT, "w", encoding="utf-8") as f:
            json.dump({"viewport": "1024x768", "steps": report, "budget": BUDGET}, f, indent=1)
    assert errors == [], errors
    over = {k: (report[k]["taps"], report[k]["keys"], b) for k, b in BUDGET.items()
            if report[k]["taps"] > b[0] or report[k]["keys"] > b[1]}
    assert not over, f"over the tap budget (taps, keys, budget): {over}"
    ctx.close()
