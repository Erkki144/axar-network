"""AXAR ONE with real server-side identity (issue #2): device enrolment, staff
PIN login, role-bound UI, manager step-up for refunds, session loss."""

from __future__ import annotations

import base64
import os
import subprocess
import sys
import re
import time

import httpx
import pytest
from playwright.sync_api import expect


from axar_pos import auth, reconcile
from conftest import ROOT, Server

# The former Windows hang (26.11.2026) was the bootstrap CLI waiting on an
# invisible console prompt for the optional owner PIN; it now gets empty stdin.
from test_cashier_ui import add, open_drawer, pay, wait_quote

KEY = base64.urlsafe_b64encode(b"e" * 32).decode()   # test-only server key
OWNER_PW = "owner-password-123"


def _bootstrap(env):
    """Owner via the real admin CLI (schema + demo seed created on the way)."""
    subprocess.run([sys.executable, "-c", "from axar_pos.config import Settings; from axar_pos.db import *;"
                    "f=init_db(make_engine(Settings.from_env().database_url)); seed_demo(f)"],
                   cwd=ROOT, env=env, check=True)
    out = subprocess.run([sys.executable, "-m", "axar_pos.cli", "bootstrap", "--tenant", "demo",
                          "--owner-name", "Omanik", "--login", "owner"], cwd=ROOT, check=True,
                         env={**env, "AXAR_POS_BOOTSTRAP_PASSWORD": OWNER_PW}, capture_output=True, text=True,
                         input="")  # never a console: the optional PIN prompt is skipped, not waited for
    env["_TOTP"] = next(l.split(": ")[1] for l in out.stdout.splitlines() if l.startswith("TOTP secret"))


@pytest.fixture
def auth_server(tmp_path):
    srv = Server(tmp_path, {"AXAR_POS_DEMO_IDENTITY": None, "AXAR_POS_SEED_DEMO": None,
                            "AXAR_POS_SECRET_KEY": KEY}, before_start=_bootstrap)
    secret = srv.env["_TOTP"]
    totp = auth.totp_at(secret, int(time.time()) // 30)
    r = httpx.post(f"{srv.base}/api/v1/auth/login", json={"tenant_id": "demo", "login": "owner",
                                                          "password": OWNER_PW, "totp": totp})
    assert r.status_code == 200, r.text
    h = {"Authorization": f"Bearer {r.json()['token']}"}
    regs = httpx.get(f"{srv.base}/api/v1/admin/devices", headers=h)
    assert regs.status_code == 200
    staff = {}
    for name, role, pin in (("Kati", "cashier", "4829"), ("Mart", "manager", "7351")):
        r = httpx.post(f"{srv.base}/api/v1/admin/staff", headers=h,
                       json={"display_name": name, "pin": pin, "roles": [{"role": role}]})
        assert r.status_code == 201, r.text
        staff[name] = r.json()["id"]
        # #81 explicit grants: the office decides which tills each person may use.
        regs = [x["id"] for x in httpx.get(f"{srv.base}/api/v1/admin/registers", headers=h).json()]
        g = httpx.put(f"{srv.base}/api/v1/admin/staff/{staff[name]}/registers", headers=h,
                      json={"register_ids": regs})
        assert g.status_code == 200, g.text

    def code():
        # Owner back office would show this; here via API. Location/register of the demo seed.
        loc_reg = subprocess.run([sys.executable, "-m", "axar_pos.cli", "enroll-code", "--tenant", "demo",
                                  "--location", "POOD1", "--register", "KASSA1", "--name", "Kassa 1"],
                                 cwd=ROOT, env=srv.env, check=True, capture_output=True, text=True)
        return loc_reg.stdout.strip().rsplit(" ", 1)[1]

    srv.enroll_code = code
    srv.staff = staff
    srv.owner_headers = h  # synthetic fixture only: setup other authenticated browser scenarios
    yield srv
    srv.stop()


def login(page, name, pin):
    """#81: the cashier types ONLY the PIN on the keypad and confirms. The
    name is not chosen (``name`` documents who the PIN belongs to)."""
    expect(page.locator(".staff-btn")).to_have_count(0)        # no name grid
    for k in pin:
        page.click(f'.pin-key[aria-label="{k}"]')
    page.click('.pin-key[aria-label="Logi sisse"]')


@pytest.fixture
def till(browser, auth_server):
    ctx = browser.new_context(viewport={"width": 1024, "height": 768})
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{auth_server.base}/one/")
    expect(page.locator("#auth-title")).to_have_text("Seadme registreerimine")
    page.fill("#enroll-code", auth_server.enroll_code())
    page.click("#enroll-submit")
    expect(page.locator("#auth-title")).to_have_text("Sisselogimine")
    yield page
    assert errors == [], errors
    ctx.close()


def test_enrol_pin_login_sell_and_wrong_pin(till, auth_server):
    login(till, "Kati", "0000")
    expect(till.locator("#auth-content .dialog-error")).to_have_text("Vale PIN.")
    login(till, "Kati", "4829")
    expect(till.locator("#auth-screen")).to_be_hidden()
    expect(till.locator("#cashier-name")).to_have_text("Kati")
    expect(till.locator("#register-select")).to_have_count(0)      # bound to this device's register; no picker
    open_drawer(till)
    add(till, "Kohv")
    pay(till, "5,00")
    expect(till.locator("#change-due")).to_have_text("Tagasi 2,50 €")



def test_provisioned_register_is_read_only_and_not_from_localstorage(till, auth_server):
    """#81: an authenticated till must display its assigned register, no picker."""
    login(till, "Kati", "4829")
    expect(till.locator("#register-select")).to_have_count(0)
    fixed = till.locator("#register-fixed-label")
    expect(fixed).to_be_visible()
    expect(fixed).to_contain_text("Kassa")
    initial_label = fixed.text_content()
    till.evaluate("localStorage.setItem('axar.one.register', '999999')")
    till.reload()
    expect(till.locator("#register-select")).to_have_count(0)
    expect(fixed).to_have_text(initial_label)
    open_drawer(till)
    add(till, "Kohv")
    pay(till, "5,00")
    expect(till.locator("#change-due")).to_have_text("Tagasi 2,50 €")


def test_device_without_register_never_guesses_a_register(browser, auth_server):
    """A real device with register=None cannot silently use the first till."""
    cmd = subprocess.run([sys.executable, "-m", "axar_pos.cli", "enroll-code",
                          "--tenant", "demo", "--location", "POOD1",
                          "--name", "Unbound-Device"], cwd=ROOT, env=auth_server.env,
                         check=True, capture_output=True, text=True)
    code = cmd.stdout.strip().rsplit(" ", 1)[1]
    ctx = browser.new_context(viewport={"width": 1024, "height": 768})
    page = ctx.new_page()
    try:
        page.goto(f"{auth_server.base}/one/")
        page.fill("#enroll-code", code)
        page.click("#enroll-submit")
        expect(page.locator("#auth-title")).to_have_text("Sisselogimine")
        # #81 fail-closed: told before any PIN, and no PIN entry at all.
        expect(page.locator("#device-not-ready")).to_contain_text("Kassa ei ole sellele seadmele õigesti määratud")
        expect(page.locator("#pin-input")).to_have_count(0)
        # Even a direct API call with a valid PIN gets no session on this device.
        token = page.evaluate("localStorage.getItem('axar.one.device.v1')")
        r = httpx.post(f"{auth_server.base}/api/v1/auth/pin-login", json={"pin": "4829"},
                       headers={"X-Device-Token": token})
        assert r.status_code == 401
        expect(page.locator("#register-select")).to_have_count(0)
        expect(page.locator("#product-grid .product")).to_have_count(0)
    finally:
        ctx.close()



def test_refund_needs_another_managers_pin_in_the_ui(till, auth_server):
    login(till, "Kati", "4829")
    open_drawer(till)
    add(till, "Latte")
    pay(till, "5,00")
    till.click("#next-customer")
    till.click('[data-mode="manager"]')
    till.locator("#sales-list button", has_text="Tagasta").first.click()
    till.locator('#modal-content button[aria-label^="Tagasta veel"]').first.click()
    till.fill("#refund-reason", "klient tagastas")
    expect(till.locator("#confirm-refund")).to_be_disabled()        # no manager approval yet
    expect(till.locator("#approver-select")).to_have_count(0)        # #81: no manager name list
    till.fill("#approver-pin", "4829")                                 # her own PIN is not an approval
    till.click("#confirm-refund")
    expect(till.locator("#modal-content")).to_contain_text("juhataja kinnitus ebaõnnestus")
    till.fill("#approver-pin", "1111")
    till.click("#confirm-refund")
    expect(till.locator("#modal-content")).to_contain_text("juhataja kinnitus ebaõnnestus")
    till.fill("#approver-pin", "7351")
    till.click("#confirm-refund")
    expect(till.locator("#refund-paid")).to_have_text("Välja 3,80 €")
    me = auth_server.staff["Mart"]
    assert me  # approver recorded server-side (see tests/test_auth.py for the record check)


def test_lock_and_session_loss_return_to_pin_screen(till, auth_server):
    login(till, "Kati", "4829")
    expect(till.locator("#auth-screen")).to_be_hidden()
    till.click("#lock-button")
    expect(till.locator("#auth-title")).to_have_text("Sisselogimine")
    login(till, "Mart", "7351")
    expect(till.locator("#cashier-name")).to_have_text("Mart")
    # The session is revoked behind the UI's back -> next API call locks the till.
    till.evaluate("sessionStorage.setItem('axar.one.session.v1', 'revoked-token')")
    till.reload()
    expect(till.locator("#auth-title")).to_have_text("Sisselogimine")


def test_phone_mini_cart_keeps_total_and_pay_in_view(browser, auth_server):
    """Usability: on a 390 px phone the basket is below the menu; a sticky
    bar shows count + server total and pays without scrolling."""
    ctx = browser.new_context(viewport={"width": 390, "height": 844})
    page = ctx.new_page()
    page.goto(f"{auth_server.base}/one/")
    page.fill("#enroll-code", auth_server.enroll_code())
    page.click("#enroll-submit")
    for k in "4829":
        page.click(f'.pin-key[aria-label="{k}"]')
    page.click('.pin-key[aria-label="Logi sisse"]')
    expect(page.locator("#mode-pill")).to_contain_text("kassapidaja")
    expect(page.locator("#mini-cart")).to_be_hidden()
    open_drawer(page)
    add(page, "Kohv", 2)
    bar = page.locator("#mini-cart")
    expect(bar).to_be_visible()
    expect(page.locator("#mini-total")).to_have_text("5,00 €")
    assert bar.bounding_box()["y"] + bar.bounding_box()["height"] <= 844   # inside the viewport
    page.click("#mini-pay")
    page.fill("#tender-input", "5,00")
    page.click("#confirm-payment")
    expect(page.locator("#change-due")).to_have_text("Tagasi 0,00 €")
    page.click("#next-customer")
    expect(bar).to_be_hidden()
    ctx.close()


def test_kitchen_view_respects_permissions(till, auth_server):
    login(till, "Kati", "4829")       # cashier: may see tickets, may not mark them ready
    till.click('[data-mode="tables"]')
    till.locator("#table-grid .table-card", has_text="Laud 01").click()
    add(till, "Päevasupp")
    expect(till.locator("#basket-count")).to_have_text("1")
    till.click("#send-button")
    till.click('[data-mode="kitchen"]')
    ticket = till.locator(".ticket", has_text="Laud 01")
    expect(ticket).to_contain_text("Valmis märgib köök")
    expect(ticket.locator("button.ticket-ready")).to_be_hidden()
    till.click('[data-mode="manager"]')
    # A cashier never asks for the tenant report; they see their own shift instead (no red refusal).
    expect(till.locator("#report")).to_contain_text("Vahetus")
    expect(till.locator("#report")).not_to_contain_text("Müük")


def test_office_needs_a_back_office_login_and_keeps_the_till_session(till, auth_server):
    """#76: the till and the office are two applications with two logins. The
    till has no office entry at all; the office at /office/ needs password +
    TOTP even for a manager already signed in at the till; a failed office
    login never touches the till session, and the office never sees the till."""
    login(till, "Mart", "7351")                                        # a manager at the till
    expect(till.locator('[data-mode="office"]')).to_have_count(0)      # no office inside the till
    expect(till.locator('[data-mode="inventory"]')).to_have_count(0)
    office = till.context.new_page()
    office.goto(f"{auth_server.base}/office/")
    expect(office.locator("#login-user")).to_be_visible()               # only the login, no office data
    expect(office.locator("#office-tab-recon")).to_have_count(0)
    office.fill("#login-tenant", "demo")
    office.fill("#login-user", "owner")
    office.fill("#login-password", OWNER_PW)
    office.fill("#login-totp", "000000")
    office.click("#login-submit")
    expect(office.locator("#office-login-form .dialog-error")).not_to_be_empty()
    step = int(time.time()) // 30 + 1                                   # newer than the fixture's login step
    office.fill("#login-user", "owner")
    office.fill("#login-password", OWNER_PW)
    office.fill("#login-totp", auth.totp_at(auth_server.env["_TOTP"], step))
    office.click("#login-submit")
    expect(office.locator("#today-figures")).to_be_visible()             # the first page after signing in
    office.click("#office-tab-recon")
    office.click("#recon-run")
    expect(office.locator("#recon-list .recon-row")).to_have_count(len(reconcile.RULES))
    expect(office.locator("#recon-list .recon-row.fail")).to_have_count(0)
    office.click("#office-tab-settings")
    expect(office.locator("#offline-limit")).to_have_value("72")
    expect(office.locator("#product-grid")).to_have_count(0)            # no till inside the office
    # The till session is untouched by everything above.
    expect(till.locator("#auth-screen")).to_be_hidden()
    expect(till.locator("#cashier-name")).to_have_text("Mart")
    # Logging out of the office does not log out the till, and back.
    office.click("#office-logout")
    expect(office.locator("#login-user")).to_be_visible()
    expect(till.locator("#cashier-name")).to_have_text("Mart")


# ------------------------------------------------- #81 measured tap journey


@pytest.mark.parametrize("width,height", [(1366, 768), (1024, 768)])
def test_pin_only_tap_journey_is_measured(browser, auth_server, width, height):
    """Owner P0 #81: PIN only, one input, the device's own register.

    Counts every tap from the locked screen to a finished cash sale, the
    errors on the way and the login latency, and writes them to
    ``AXAR_TAP_REPORT`` (CI artifact) so the numbers are evidence, not claims."""
    ctx = browser.new_context(viewport={"width": width, "height": height})
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{auth_server.base}/one/")
    page.fill("#enroll-code", auth_server.enroll_code())
    page.click("#enroll-submit")
    expect(page.locator("#auth-title")).to_have_text("Sisselogimine")
    expect(page.locator("#device-where")).to_contain_text("Kassa 1")   # informative, not a choice
    expect(page.locator(".staff-btn")).to_have_count(0)
    expect(page.locator("#auth-content select")).to_have_count(0)

    taps = 0

    def tap(sel):
        nonlocal taps
        page.click(sel)
        taps += 1

    # A wrong PIN first: generic answer, nothing opens.
    for k in "1111":
        tap(f'.pin-key[aria-label="{k}"]')
    tap('.pin-key[aria-label="Logi sisse"]')
    expect(page.locator("#auth-content .dialog-error")).to_have_text("Vale PIN.")
    wrong_taps, taps = taps, 0

    for k in "4829":
        tap(f'.pin-key[aria-label="{k}"]')
    t0 = time.perf_counter()
    tap('.pin-key[aria-label="Logi sisse"]')
    expect(page.locator("#auth-screen")).to_be_hidden()
    expect(page.locator("#cashier-name")).to_have_text("Kati")
    login_ms = round((time.perf_counter() - t0) * 1000)
    login_taps = taps
    expect(page.locator("#register-fixed-label")).to_contain_text("Kassa 1")
    expect(page.locator("#register-select")).to_have_count(0)
    assert login_taps == len("4829") + 1        # the PIN and one confirm, nothing else

    open_drawer(page)
    taps = 0
    tap('#product-grid button[aria-label^="Lisa ostukorvi: Kohv,"]')
    wait_quote(page)
    tap("#pay-button")
    page.fill("#tender-input", "2,50")
    tap("#confirm-payment")
    expect(page.locator("#change-due")).to_have_text("Tagasi 0,00 €")
    sale_taps = taps
    assert errors == [], errors
    report = os.environ.get("AXAR_TAP_REPORT")
    if report:
        import json

        with open(report, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"viewport": f"{width}x{height}", "wrong_pin_taps": wrong_taps,
                                 "login_taps": login_taps, "login_ms": login_ms,
                                 "sale_taps_excl_amount": sale_taps, "page_errors": len(errors)}) + "\n")
    ctx.close()


def _office_login(page, auth_server):
    page.goto(f"{auth_server.base}/office/")
    page.fill("#login-tenant", "demo")
    page.fill("#login-user", "owner")
    page.fill("#login-password", OWNER_PW)
    step = int(time.time()) // 30 + 1                                   # newer than the fixture's login step
    page.fill("#login-totp", auth.totp_at(auth_server.env["_TOTP"], step))
    page.click("#login-submit")
    page.click("#office-tab-staff")
    expect(page.locator("#staff-list")).to_be_visible()


def test_office_generates_a_pin_and_limits_tills_and_the_till_obeys(till, auth_server):
    """#81 office side: the manager adds a person and the SERVER generates the
    PIN (shown once); the manager takes a till away from a cashier and the
    cashier's open till session ends at the next action; that PIN no longer
    opens this till."""
    login(till, "Kati", "4829")
    expect(till.locator("#cashier-name")).to_have_text("Kati")
    office = till.context.new_page()
    _office_login(office, auth_server)
    kati = office.locator("#staff-list li", has_text="Kati")
    expect(kati.locator(".staff-info")).to_contain_text("PIN korras")
    expect(kati.locator(".staff-info")).to_contain_text("Kassad: Kassa 1, Kassa 2")  # explicit, never "all"
    expect(office.locator("#staff-legacy-warning")).to_have_count(0)

    # New person: no PIN typed by the manager; the server picks a unique one.
    office.click("#staff-create summary")
    office.fill("#staff-new-name", "Liis")
    office.select_option("#staff-new-role", "cashier")
    office.click("#staff-new-save")
    pin = office.locator("#staff-pin-value").inner_text()
    if os.environ.get("AXAR_SHOT_DIR"):
        office.screenshot(path=os.path.join(os.environ["AXAR_SHOT_DIR"], "office-pin-once.png"), full_page=True)
    assert pin.isascii() and pin.isdigit() and len(pin) == 4
    office.click("#staff-pin-hide")
    expect(office.locator("#staff-pin-value")).to_have_count(0)
    # The new person got explicit grants for the chosen location's tills.
    expect(office.locator("#staff-list li", has_text="Liis").locator(".staff-info")).to_contain_text("Kassa 1")

    # Kati may no longer work on Kassa 1.
    kati.locator(".staff-edit-grants").click()
    office.uncheck('#staff-grants input[data-register="KASSA1"]')
    office.click("#staff-grants-save")
    expect(office.locator("#staff-list li", has_text="Kati").locator(".staff-info")).to_contain_text("Kassa 2")
    if os.environ.get("AXAR_SHOT_DIR"):                                 # evidence for the PR
        office.screenshot(path=os.path.join(os.environ["AXAR_SHOT_DIR"], "office-staff-grants.png"), full_page=True)

    till.click('[data-mode="manager"]')                                 # any next action
    expect(till.locator("#auth-title")).to_have_text("Sisselogimine")
    login(till, "Kati", "4829")
    expect(till.locator("#auth-content .dialog-error")).to_have_text("Vale PIN.")
    login(till, "Liis", pin)                                            # the generated PIN works here
    expect(till.locator("#cashier-name")).to_have_text("Liis")
    office.close()


def test_a_new_pin_locks_the_till_that_the_old_one_opened(till, auth_server):
    """F197: somebody else knows Kati's PIN and stands at an open till. The office gives a new PIN: that till locks
    without a press, the old PIN does not open it and Kati goes on with the new one."""
    login(till, "Kati", "4829")
    open_drawer(till)
    add(till, "Kohv")
    office = till.context.new_page()
    _office_login(office, auth_server)
    office.locator("#staff-list li", has_text="Kati").locator(".staff-gen-pin").click()
    expect(office.locator("#staff-pin-once")).to_contain_text("sellega avatud kassad lukustuvad")
    pin = office.locator("#staff-pin-value").inner_text()

    expect(till.locator("#auth-title")).to_have_text("Sisselogimine", timeout=30_000)
    login(till, "Kati", "4829")
    expect(till.locator("#auth-content .dialog-error")).to_have_text("Vale PIN.")
    login(till, "Kati", pin)
    expect(till.locator("#cashier-name")).to_have_text("Kati")
    expect(till.locator("body")).to_contain_text("Ühendatud · reaalajas")     # the till is loaded
    pay(till, "5,00")                                   # the coffee is still in the basket
    expect(till.locator("#change-due")).to_have_text("Tagasi 2,50 €")
    expect(office.locator("#staff-pin-value")).to_have_text(pin)       # the office itself stays signed in
    office.close()


def test_office_enrols_and_revokes_a_device_and_deactivates_a_person(till, auth_server, browser):
    """Button audit G4/G7: devices and leaving staff are managed from OFFICE and
    stay visible there (also after a reload); the tills obey at once."""
    login(till, "Kati", "4829")
    expect(till.locator("#cashier-name")).to_have_text("Kati")
    office = till.context.new_page()
    _office_login(office, auth_server)
    office.click("#office-tab-devices")
    first = office.locator("#device-list li", has_text="Kassa 1")       # the fixture's till
    expect(first).to_have_count(1)
    expect(first.locator(".device-info")).not_to_contain_text("viimati kasutatud —")  # Kati's login counts

    # New device for Kassa 2: a one-time code, shown once.
    office.click("#device-create summary")
    if os.environ.get("AXAR_SHOT_DIR"):
        office.screenshot(path=os.path.join(os.environ["AXAR_SHOT_DIR"], "office-devices.png"), full_page=True)
    office.fill("#device-new-name", "Tahvel 2")
    opt = office.locator("#device-new-register option", has_text="Kassa 2")
    expect(opt).to_have_count(1)
    office.select_option("#device-new-register", value=opt.get_attribute("value"))
    office.click("#device-new-save")
    code = office.locator("#device-code-value").inner_text()
    ctx2 = browser.new_context(viewport={"width": 1024, "height": 768})
    tablet = ctx2.new_page()
    tablet.goto(f"{auth_server.base}/one/")
    tablet.fill("#enroll-code", code)
    tablet.click("#enroll-submit")
    expect(tablet.locator("#auth-title")).to_have_text("Sisselogimine")

    office.click("#office-tab-staff")                                    # away and back: read from the server
    office.click("#office-tab-devices")
    row = office.locator("#device-list li", has_text="Tahvel 2")
    expect(row).to_contain_text("Kassa 2")
    expect(row.locator(".device-info")).not_to_contain_text("Tühistatud")

    # Revoke it: two steps; afterwards it is listed as revoked and cannot log in.
    row.locator(".device-revoke").click()
    office.locator("#device-list li", has_text="Tahvel 2").locator(".device-revoke-confirm").click()
    expect(office.locator("#device-list li", has_text="Tahvel 2").locator(".device-info")).to_contain_text("Tühistatud")
    login(tablet, "Mart", "7351")
    expect(tablet.locator("#auth-content .dialog-error")).to_be_visible()
    ctx2.close()

    # Kati leaves: two steps; her open till session ends and her PIN no longer works.
    office.click("#office-tab-staff")
    kati = office.locator("#staff-list li", has_text="Kati")
    kati.locator(".staff-deactivate").click()
    office.locator("#staff-list li", has_text="Kati").locator(".staff-deactivate-confirm").click()
    expect(office.locator("#staff-list li", has_text="Kati").locator(".staff-info")).to_contain_text("Deaktiveeritud")
    till.click('[data-mode="manager"]')
    expect(till.locator("#auth-title")).to_have_text("Sisselogimine")
    login(till, "Kati", "4829")
    expect(till.locator("#auth-content .dialog-error")).to_have_text("Vale PIN.")
    office.close()


def test_office_activity_log_shows_who_did_what_and_the_problems(till, auth_server):
    """Button audit G5: logins, wrong PINs and office changes are readable in
    OFFICE afterwards, with names, and can be narrowed to the problems."""
    login(till, "Kati", "0000")                                          # wrong PIN
    expect(till.locator("#auth-content .dialog-error")).to_have_text("Vale PIN.")
    login(till, "Kati", "4829")
    expect(till.locator("#cashier-name")).to_have_text("Kati")
    office = till.context.new_page()
    _office_login(office, auth_server)
    office.click("#office-tab-log")
    ok = office.locator('#log-list li[data-event="login.pin"]', has_text="korras").first
    expect(ok).to_contain_text("Kassa PIN-sisselogimine")
    expect(ok.locator(".log-info")).to_contain_text("kes: Kati · seade: Kassa 1")
    expect(office.locator('#log-list li[data-event="login.password"]').first).to_contain_text("Omanik")
    office.check("#log-problems")
    expect(office.locator("#log-list li.ok")).to_have_count(0)
    bad = office.locator('#log-list li[data-event="login.pin"]').first
    expect(bad).to_contain_text("ebaõnnestus")
    expect(bad.locator(".log-info")).to_have_text("seade: Kassa 1 · PIN ei sobinud")   # plain words, no "mode=..."
    if os.environ.get("AXAR_SHOT_DIR"):
        office.screenshot(path=os.path.join(os.environ["AXAR_SHOT_DIR"], "office-log.png"), full_page=True)
    office.close()


def test_unsaved_stock_work_waits_for_its_own_person_only(browser, auth_server):
    """A session that ran out must not cost the half-written form; the next person must not see it."""
    ctx = browser.new_context()
    page = ctx.new_page()
    answer = {}
    page.on("response", lambda r: answer.update(body=r.text()) if r.url.endswith("/auth/login") and r.ok else None)
    _office_login(page, auth_server)
    page.click('[data-tab="invoices"]')

    def write(name):
        page.click('[data-tab="warehouses"]')
        page.fill("#wh-name", name)

    def runs_out_and_back(who=None, by_hand=False):
        if by_hand:
            page.route("**/auth/logout", lambda r: r.fulfill(status=204))          # the token is used again below
            page.click("#office-logout")
        else:
            page.route("**/api/v1/inventory/**", lambda r: r.fulfill(status=401, content_type="application/json", body='{"detail": "x"}'))
            page.click('[data-tab="stock"]')
        expect(page.locator("#login-user")).to_be_visible()
        page.unroute("**/api/v1/inventory/**")
        # one code works once in 30 s: the answer of the first login is given again
        page.route("**/auth/login", lambda r: r.fulfill(status=200, content_type="application/json", body=answer["body"]))
        if who:
            def other(route):
                got = route.fetch()
                route.fulfill(response=got, json={**got.json(), "staff_id": who})
            page.route("**/auth/me", other)
        for x in ("tenant", "user", "password", "totp"):
            page.fill(f"#login-{x}", "x")
        page.click("#login-submit")
        expect(page.locator('[data-group="Ladu"]')).to_be_visible()

    write("Külmladu")
    runs_out_and_back()
    page.click('[data-tab="warehouses"]')
    expect(page.locator("#wh-name")).to_have_value("Külmladu")
    runs_out_and_back(who="keegi-teine")
    expect(page.locator('[data-tab="warehouses"]')).to_have_text("Laod")
    page.click('[data-tab="warehouses"]')
    expect(page.locator("#wh-name")).to_have_value("")
    write("Baar")
    runs_out_and_back(by_hand=True)                                                # signed out on purpose: nothing stays
    page.click('[data-tab="warehouses"]')
    expect(page.locator("#wh-name")).to_have_value("")
    ctx.close()


def test_a_pin_shown_once_is_not_there_for_the_next_person(browser, auth_server):
    """F97: the PIN, the authenticator key and the device code of one manager stood in the office after they had signed
    out, for whoever signed in next at the same open page. Unsaved text of the forms went the same way."""
    ctx = browser.new_context()
    page = ctx.new_page()
    answer = {}
    page.on("response", lambda r: answer.update(body=r.text()) if r.url.endswith("/auth/login") and r.ok else None)
    page.route("**/auth/login", lambda r: r.fulfill(status=401, content_type="application/json", body=(
        '{"error": "invalid_credentials", "message": "wrong login, password or code"}')))
    page.goto(f"{auth_server.base}/office/")
    page.click("#login-submit")
    expect(page.locator(".dialog-error")).to_contain_text("Kasutajanimi, parool või kood on vale")
    page.unroute("**/auth/login")
    _office_login(page, auth_server)
    page.click("#staff-create summary")
    page.fill("#staff-new-name", "Uus Mees")
    page.press("#staff-new-name", "Enter")
    expect(page.locator("#staff-pin-value")).to_have_text(re.compile(r"^\d{4}$"))
    if not page.locator("#staff-new-name").is_visible():
        page.click("#staff-create summary")
    page.fill("#staff-new-name", "Uus Mees")
    page.press("#staff-new-name", "Enter")
    expect(page.locator("#staff-create")).to_contain_text("Sellise nimega töötaja on juba olemas")
    expect(page.locator("#staff-new-name")).to_have_attribute("aria-invalid", "true")
    page.click("#office-tab-devices")
    page.click("#device-create summary")
    page.fill("#device-new-name", "Tahvel 2")
    page.press("#device-new-name", "Enter")
    expect(page.locator("#device-code-value")).not_to_be_empty()
    page.click("#office-tab-staff")
    expect(page.locator("#staff-pin-value")).to_be_visible()                      # the same person still finds it
    expect(page.locator("#staff-new-name")).to_have_value("Uus Mees")

    page.route("**/auth/logout", lambda r: r.fulfill(status=204))                 # the token is used again below
    page.click("#office-logout")
    page.route("**/auth/login", lambda r: r.fulfill(status=200, content_type="application/json", body=answer["body"]))
    for x in ("tenant", "user", "password", "totp"):
        page.fill(f"#login-{x}", "x")
    page.click("#login-submit")
    page.click("#office-tab-staff")
    expect(page.locator("#staff-list")).to_be_visible()
    expect(page.locator("#staff-pin-once")).to_have_count(0)
    expect(page.locator("#staff-new-name")).to_have_value("")
    page.click("#office-tab-devices")
    expect(page.locator("#device-create")).to_be_visible()
    expect(page.locator("#device-code-once")).to_have_count(0)
    ctx.close()


def test_the_next_person_finds_the_lists_whole(browser, auth_server):
    """What one person ordered or looked for in a list is not there for the next one who signs in at the same open page."""
    ctx = browser.new_context()
    page = ctx.new_page()
    answer = {}
    page.on("response", lambda r: answer.update(body=r.text()) if r.url.endswith("/auth/login") and r.ok else None)
    _office_login(page, auth_server)
    page.click("#office-tab-catalog")
    page.locator(".cat-products .list-by").first.click()
    ordered = page.locator(".cat-products th[aria-sort=ascending], .cat-products th[aria-sort=descending]")
    expect(ordered).to_have_count(1)
    page.click("#office-tab-staff")
    page.click("#office-tab-catalog")
    expect(ordered).to_have_count(1)                                              # the same person still finds it
    page.route("**/auth/logout", lambda r: r.fulfill(status=204))                 # the token is used again below
    page.click("#office-logout")
    page.route("**/auth/login", lambda r: r.fulfill(status=200, content_type="application/json", body=answer["body"]))
    for x in ("tenant", "user", "password", "totp"):
        page.fill(f"#login-{x}", "x")
    page.click("#login-submit")
    page.click("#office-tab-catalog")
    expect(page.locator(".cat-products .list-by").first).to_be_visible()
    expect(ordered).to_have_count(0)
    ctx.close()


@pytest.mark.parametrize("width", [1280, 390])
def test_a_person_is_renamed_and_given_another_role_and_stays_signed_in(till, auth_server, width):
    """F112: the office could only add or deactivate. A typo or a promotion took a new person and a new PIN."""
    login(till, "Kati", "4829")
    office = till.context.new_page()
    office.set_viewport_size({"width": width, "height": 844})
    _office_login(office, auth_server)
    kati = office.locator(f'#staff-list li[data-staff="{auth_server.staff["Kati"]}"]')
    kati.locator(".staff-change-open").click()
    office.fill("#staff-change-name", "Kati Kask")
    office.select_option(".staff-change-role", "manager")
    office.click("#staff-role-add")                                      # draws the page again: nothing typed is lost
    expect(office.locator("#staff-change-name")).to_have_value("Kati Kask")
    expect(office.locator(".staff-change-role").first).to_have_value("manager")
    office.locator(".staff-change-role").nth(1).select_option("kitchen")
    if os.environ.get("AXAR_SHOT_DIR"):
        office.screenshot(path=os.path.join(os.environ["AXAR_SHOT_DIR"], f"staff-change-{width}.png"), full_page=True)
    assert office.evaluate("document.documentElement.scrollWidth <= innerWidth")
    office.locator(".staff-role-remove").nth(1).click()
    expect(office.locator(".staff-change-role")).to_have_count(1)
    office.click("#staff-change-save")
    expect(office.locator("#staff-change")).to_have_count(0)
    expect(kati.locator(".staff-name")).to_have_text("Kati Kask")
    expect(kati).to_contain_text("juhataja · kõik kohad")
    expect(kati.locator(".staff-info")).to_contain_text("PIN korras · Kassad: Kassa 1, Kassa 2")

    # Given up: nothing is saved. A name that is taken: said beside the button, the field is marked.
    kati.locator(".staff-change-open").click()
    office.fill("#staff-change-name", "Keegi")
    office.click("#staff-change-cancel")
    expect(kati.locator(".staff-name")).to_have_text("Kati Kask")
    kati.locator(".staff-change-open").click()
    expect(office.locator("#staff-change-name")).to_have_value("Kati Kask")
    office.fill("#staff-change-name", "Mart")
    office.press("#staff-change-name", "Enter")
    expect(kati).to_contain_text("Sellise nimega töötaja on juba olemas")
    expect(office.locator("#staff-change-name")).to_have_attribute("aria-invalid", "true")
    office.click("#staff-change-cancel")

    # Somebody else changed the person after the form was opened: refused, and the form says what to do.
    kati.locator(".staff-change-open").click()
    with office.expect_response(lambda r: r.request.method == "PUT") as sent:
        office.route("**/admin/staff/*", lambda r: r.continue_(
            post_data={**r.request.post_data_json, "version": "0" * 16}))
        office.fill("#staff-change-name", "Kati Kuusk")
        office.click("#staff-change-save")
    assert sent.value.status == 409
    expect(kati).to_contain_text("Keegi muutis seda töötajat samal ajal. Midagi ei salvestatud.")
    office.unroute("**/admin/staff/*")
    office.click("#staff-change-cancel")
    expect(kati.locator(".staff-name")).to_have_text("Kati Kask")

    till.reload()                                                        # the same till session, now under the new name
    expect(till.locator("#cashier-name")).to_have_text("Kati Kask")
    office.click("#office-tab-log")
    expect(office.locator('#log-list [data-event="staff.renamed"]')).to_contain_text("endine nimi: Kati")
    expect(office.locator('#log-list [data-event="staff.roles_set"]')).to_contain_text("rollid: juhataja (kõik kohad)")
    office.close()


@pytest.mark.parametrize("width", [1280, 390])
def test_a_person_who_left_is_brought_back_with_one_press(till, auth_server, width):
    """F124: a deactivated person had no button at all, and the name stayed taken for a new one."""
    office = till.context.new_page()
    office.set_viewport_size({"width": width, "height": 844})
    _office_login(office, auth_server)
    kati = office.locator(f'#staff-list li[data-staff="{auth_server.staff["Kati"]}"]')
    before = kati.locator(".staff-info").inner_text()
    kati.locator(".staff-deactivate").click()
    kati.locator(".staff-deactivate-confirm").click()
    expect(kati.locator(".staff-info")).to_contain_text("Deaktiveeritud")

    # Added anew under the same name: the form points at the person who is there already.
    office.click("#staff-create summary")
    office.fill("#staff-new-name", "Kati")
    office.click("#staff-new-save")
    expect(office.locator("#staff-create")).to_contain_text("Kati on siin varem töötanud. Vajuta nimekirjas tema juures „Too tagasi tööle“.")
    office.fill("#staff-new-name", "")
    if os.environ.get("AXAR_SHOT_DIR"):
        office.screenshot(path=os.path.join(os.environ["AXAR_SHOT_DIR"], f"staff-return-{width}.png"), full_page=True)
    assert office.evaluate("document.documentElement.scrollWidth <= innerWidth")

    kati.locator(".staff-return").click()
    expect(office.locator("#staff-pin-once")).to_contain_text("Uus PIN töötajale Kati")
    pin = office.locator("#staff-pin-value").inner_text()
    expect(kati.locator(".staff-info")).to_have_text(before)
    expect(kati.locator(".staff-return")).to_have_count(0)
    login(till, "Kati", "4829")                                          # the PIN of then
    expect(till.locator("#auth-content .dialog-error")).to_have_text("Vale PIN.")
    login(till, "Kati", pin)
    expect(till.locator("#cashier-name")).to_have_text("Kati")
    office.click("#office-tab-log")
    expect(office.locator('#log-list [data-event="staff.return"]')).to_contain_text("Töötaja tagasi tööl")
    office.close()


def test_a_missing_short_or_wrong_code_is_explained(browser, auth_server):
    """The owner saw „Viga 422" under an empty field (30.12)."""
    page = browser.new_page()
    page.goto(auth_server.base + "/one/")
    page.click("#enroll-submit")
    said = page.locator("#auth-content [role=alert]")
    expect(said).to_have_text("Sisesta registreerimiskood.")
    page.fill("#enroll-code", "123")
    page.press("#enroll-code", "Enter")
    expect(said).to_contain_text("Kood on liiga lühike")
    page.fill("#enroll-code", "VALE-KOOD-123")
    page.click("#enroll-submit")
    expect(said).to_contain_text("See kood ei kehti")
    expect(page.locator("#enroll-submit")).to_be_enabled()


def _asked(till, held, n):
    for _ in range(200):
        if len(held) >= n:
            return
        till.wait_for_timeout(50)
    raise AssertionError(f"the till asked {len(held)} times, not {n}")


def test_the_last_persons_refresh_does_not_stop_the_next_persons_till(till):
    """F195: the till stood on "Laadin tooteid…" for good when one person locked it and the next signed in at once."""
    login(till, "Kati", "4829")
    expect(till.locator("#product-grid .product").first).to_be_visible()
    drawers, old, products = [], [], []

    def drawer(route):                                  # 1: the page loads; 2: the live stream has just said hello
        drawers.append(1)
        old.append(route) if len(drawers) == 2 else route.continue_()
    till.route("**/api/v1/registers/*/drawer", drawer)
    till.reload()
    _asked(till, old, 1)
    till.click("#lock-button")
    till.route("**/api/v1/products?*", lambda route: products.append(route))
    login(till, "Mart", "7351")
    _asked(till, products, 1)
    old[0].continue_()                                  # Kati's refresh goes on, now under Mart
    till.wait_for_timeout(500)
    till.unroute("**/api/v1/products?*")
    for route in products:
        route.continue_()
    expect(till.locator("#cashier-name")).to_have_text("Mart")
    expect(till.locator("#product-grid .product").first).to_be_visible()


def test_a_load_left_behind_does_not_take_the_next_persons_screen(till):
    """F195: the till was locked while it still loaded; the late refusal of that load stood on the next person's screen."""
    login(till, "Kati", "4829")
    expect(till.locator("#product-grid .product").first).to_be_visible()
    old = []
    till.route("**/api/v1/registers", lambda route: route.continue_() if old else old.append(route))
    till.reload()
    _asked(till, old, 1)
    till.click("#lock-button")
    login(till, "Mart", "7351")
    expect(till.locator("#product-grid .product").first).to_be_visible()
    old[0].fulfill(status=401, json={"error": "unauthorized", "message": "session ended"})
    till.wait_for_timeout(300)
    expect(till.locator("#boot-retry")).to_have_count(0)
    expect(till.locator("#product-grid .product").first).to_be_visible()
    expect(till.locator("#auth-screen")).to_be_hidden()
