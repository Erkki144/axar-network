"""The whole journey from an EMPTY server to a closed day, only through the
screens a real company uses (no command line, no demo identity, no seed):

1. /setup/        the installer creates the company, outlet, tills and owner
2. office         the owner signs in (password + authenticator), adds a
                  cashier and a manager (server-generated PINs), gives the
                  manager an office login, binds a device to Kassa 1 and
                  proposes a product price
3. office (2nd)   the manager approves the price (four eyes)
4. till           the device is bound with the code once; the cashier types
                  only her PIN, opens the shift, sells, refunds with the
                  manager's PIN, closes the shift
5. office         the daily report shows the sale and the refund

Screenshots of every step go to AXAR_SHOT_DIR when set (owner's guide).
"""

from __future__ import annotations

import base64
import os
import time

import pytest
from playwright.sync_api import expect

from axar_pos import auth
from conftest import Server

KEY = base64.urlsafe_b64encode(b"z" * 32).decode()   # test-only server key
CODE = "E2E-SETUP-0001"
OWNER_PW = "omaniku-parool-123"
MGR_PW = "juhi-parool-12345"


def shot(page, name):
    d = os.environ.get("AXAR_SHOT_DIR")
    if d:
        page.screenshot(path=os.path.join(d, f"{name}.png"), full_page=True)


_last_step = {}


def totp(secret):
    """A code for a 30 s step this secret has not used yet (replay protection)."""
    step = max(int(time.time()) // 30, _last_step.get(secret, 0) + 1)
    _last_step[secret] = step
    return auth.totp_at(secret, step)


def office_login(page, base, tenant, login, password, secret):
    page.goto(f"{base}/office/?tenant={tenant}")
    expect(page.locator("#login-tenant")).to_have_value(tenant)
    page.fill("#login-user", login)
    page.fill("#login-password", password)
    page.fill("#login-totp", totp(secret))
    page.click("#login-submit")
    expect(page.locator("#office-logout")).to_be_visible()


@pytest.fixture
def empty_server(tmp_path):
    srv = Server(tmp_path, {"AXAR_POS_DEMO_IDENTITY": None, "AXAR_POS_SEED_DEMO": None,
                            "AXAR_POS_SECRET_KEY": KEY, "AXAR_POS_SETUP_CODE": CODE,
                            "AXAR_POS_INPROCESS_WORKER": "1"})
    yield srv
    srv.stop()


def test_empty_server_to_closed_day_through_the_screens_only(browser, empty_server):
    base = empty_server.base
    errors = []

    def page_in(ctx):
        p = ctx.new_page()
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.on("dialog", lambda d: d.accept())
        return p

    office_ctx = browser.new_context(viewport={"width": 1366, "height": 900})
    office = page_in(office_ctx)

    # 1. first-run setup
    office.goto(base + "/")
    expect(office.locator("h1")).to_have_text("Esmane seadistus")
    shot(office, "01-setup")
    # A mistake is said in words, visibly, at the wrong field (owner saw "nothing happens").
    office.click("#setup-submit")                                       # nothing filled in yet
    expect(office.locator("#setup-msg")).to_contain_text("seadistuskood")
    expect(office.locator("#setup-msg")).to_be_in_viewport()
    expect(office.locator("#setup-code")).to_be_focused()
    office.fill("#setup-code", CODE)
    office.fill("#setup-company", "Mari Kohvik OÜ")
    office.fill("#setup-location", "Kesklinna kohvik")
    office.fill("#setup-tills", "Kassa 1, Kassa 2")
    office.fill("#setup-owner", "Mari Maasikas")
    office.fill("#setup-login", "mari")
    office.fill("#setup-password", OWNER_PW)
    office.fill("#setup-password2", OWNER_PW)
    office.click("#setup-submit")
    expect(office.locator("h1")).to_have_text("Valmis")
    owner_secret = office.locator("#setup-totp-secret").inner_text().replace(" ", "")
    shot(office, "02-setup-done")
    tenant = "mari-kohvik-ou"

    # 2. office: staff, manager office login, device code, product proposal
    office_login(office, base, tenant, "mari", OWNER_PW, owner_secret)
    office.click("#office-tab-staff")
    pins = {}
    for name, role, where in (("Kati", "cashier", "Kesklinna kohvik"), ("Mart", "manager", "Kõik müügikohad")):
        office.click("#staff-create summary")
        office.fill("#staff-new-name", name)
        office.select_option("#staff-new-role", role)
        office.select_option("#staff-new-location", label=where)
        office.click("#staff-new-save")
        pins[name] = office.locator("#staff-pin-value").inner_text()
        office.click("#staff-pin-hide")
    mart = office.locator("#staff-list li", has_text="Mart")
    mart.locator(".staff-office-login").click()
    office.fill("#staff-creds-login", "mart")
    office.fill("#staff-creds-password", MGR_PW)
    office.click("#staff-creds-save")
    mgr_secret = office.locator("#staff-totp-value").inner_text().replace(" ", "")
    shot(office, "03-office-staff")
    office.click("#staff-totp-hide")

    office.click("#office-tab-outlets")
    office.locator('li.till-row[data-register="K1"] .enroll-new').click()
    device_code = office.locator("#enroll-code-value").inner_text()
    shot(office, "04-office-device-code")

    office.click("#office-tab-catalog")
    office.fill("#new-sku", "SELJ")
    office.fill("#new-name", "Seljanka")
    office.fill("#new-price", "6,50")
    office.click("#new-submit")
    expect(office.locator("#cat-pending")).to_contain_text("Seljanka")

    # 3. a second person approves the price (four eyes)
    mgr_ctx = browser.new_context(viewport={"width": 1366, "height": 900})
    manager = page_in(mgr_ctx)
    office_login(manager, base, tenant, "mart", MGR_PW, mgr_secret)
    manager.click("#office-tab-catalog")
    manager.locator("#cat-pending li[data-version]", has_text="Seljanka").locator(".cat-approve").click()
    expect(manager.locator("#cat-pending")).not_to_contain_text("Seljanka")
    shot(manager, "05-manager-approved-price")

    # 4. the till: bind once, then PIN only
    till_ctx = browser.new_context(viewport={"width": 1024, "height": 768})
    till = page_in(till_ctx)
    till.goto(base + "/one/")
    till.fill("#enroll-code", device_code)
    till.click("#enroll-submit")
    expect(till.locator("#auth-title")).to_have_text("Sisselogimine")
    expect(till.locator(".staff-btn")).to_have_count(0)
    shot(till, "06-till-pin")
    for k in pins["Kati"]:
        till.click(f'.pin-key[aria-label="{k}"]')
    till.click('.pin-key[aria-label="Logi sisse"]')
    expect(till.locator("#cashier-name")).to_have_text("Kati")
    expect(till.locator("#register-fixed-label")).to_contain_text("Kassa 1")
    till.click("#open-drawer")
    till.fill("#float-input", "50,00")
    till.click("#confirm-open-drawer")
    expect(till.locator("#drawer-status")).to_contain_text("avatud")
    till.locator('#product-grid button[aria-label^="Lisa ostukorvi: Seljanka,"]').click()
    expect(till.locator("#quote-state")).to_have_text("Summad arvutas server.")
    till.click("#pay-button")
    till.fill("#tender-input", "10,00")
    till.click("#confirm-payment")
    expect(till.locator("#change-due")).to_have_text("Tagasi 3,50 €")
    shot(till, "07-till-sale")
    till.click("#next-customer")

    till.click('[data-mode="manager"]')
    till.locator("#sales-list button", has_text="Tagasta").first.click()
    till.locator('#modal-content button[aria-label^="Tagasta veel"]').first.click()
    till.fill("#refund-reason", "klient muutis meelt")
    till.fill("#approver-pin", pins["Mart"])
    till.click("#confirm-refund")
    expect(till.locator("#refund-paid")).to_have_text("Välja 6,50 €")
    shot(till, "08-till-refund")
    till.click("#modal-content .primary-btn")

    till.click("#close-drawer")
    till.fill("#counted-input", "50,00")
    till.click("#close-next")
    till.click("#confirm-close")
    expect(till.locator("#modal-content")).to_contain_text("Kassa suletud")
    shot(till, "09-till-closed")

    # 5. office: the day in numbers
    office.click("#office-tab-report")
    summary = office.locator("#report-summary")
    expect(summary).to_contain_text("Müüke1")
    expect(summary).to_contain_text("Müügid kokku6,50 €")
    expect(summary).to_contain_text("Tagastusi1 · 6,50 €")
    expect(summary).to_contain_text("Neto käive0,00 €")
    expect(office.locator("#report-by-register")).to_contain_text("Kassa 1")
    shot(office, "10-office-daily-report")

    assert errors == [], errors
    for ctx in (office_ctx, mgr_ctx, till_ctx):
        ctx.close()
