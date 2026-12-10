"""Golden journey step 1 (#60): a brand-new installation is set up in the
browser, with no command line, SQL or seed data. Whoever runs the server reads
the one-time setup code from its output; the owner then signs in to the office
with the authenticator code shown once, and finds the outlet's tills."""

from __future__ import annotations

import base64
import time

import httpx
from playwright.sync_api import expect

from axar_pos import auth
from conftest import Server

KEY = base64.urlsafe_b64encode(b"s" * 32).decode()   # test-only server key
CODE = "E2E-SETUP-7731"                               # test-only setup code
PW = "first-owner-pass-42"


def test_empty_install_is_set_up_in_the_browser_and_the_owner_signs_in(browser, tmp_path):
    srv = Server(tmp_path, {"AXAR_POS_DEMO_IDENTITY": None, "AXAR_POS_SEED_DEMO": None,
                            "AXAR_POS_SECRET_KEY": KEY, "AXAR_POS_SETUP_CODE": CODE})
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    page = ctx.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        page.goto(f"{srv.base}/")                                  # a fresh install opens the setup
        expect(page).to_have_url(f"{srv.base}/setup/")
        for sel, value in (("#setup-code", "WRONG-CODE"), ("#setup-company", "Kohvik Kask OÜ"),
                           ("#setup-location", "Kesklinn"), ("#setup-tills", "Kassa 1, Baar"),
                           ("#setup-owner", "Mari Kask"), ("#setup-login", "mari"),
                           ("#setup-password", PW), ("#setup-password2", PW)):
            page.fill(sel, value)
        page.click("#setup-submit")
        expect(page.locator("#setup-msg")).to_contain_text("Seadistuskood on vale")
        assert httpx.get(f"{srv.base}/api/v1/setup").json()["needed"] is True   # nothing was created

        page.fill("#setup-code", CODE)
        page.click("#setup-submit")
        secret = page.locator("#setup-totp-secret").inner_text().replace(" ", "")
        expect(page.locator("#setup-facts")).to_contain_text("Kasutajanimi: mari")
        assert len(secret) >= 16
        assert httpx.get(f"{srv.base}/api/v1/setup").json()["needed"] is False  # closed for good

        page.click("#setup-open-office")                           # carries the company ID along
        expect(page.locator("#login-tenant")).not_to_have_value("")
        page.fill("#login-user", "mari")
        page.fill("#login-password", PW)
        page.fill("#login-totp", auth.totp_at(secret, int(time.time()) // 30))
        page.click("#login-submit")
        expect(page.locator("#office-who")).to_contain_text("Mari Kask")
        page.click("#office-tab-devices")
        body = page.locator("#office-body")
        expect(body).to_contain_text("Ühtegi seadet pole veel seotud")
        page.locator("#device-new-name").wait_for(state="attached")
        regs = page.locator("#office-body select option").all_text_contents()
        assert any("Kassa 1" in r for r in regs) and any("Baar" in r for r in regs), regs

        again = ctx.new_page()                                     # setup cannot be run a second time
        again.goto(f"{srv.base}/setup/")
        expect(again.locator("#setup-root")).to_contain_text("juba seadistatud")
        r = httpx.post(f"{srv.base}/api/v1/setup", json={
            "setup_code": CODE, "company_name": "Teine", "location_name": "Teine koht",
            "register_names": ["K"], "owner_name": "Keegi", "login": "keegi", "password": PW})
        assert r.status_code == 409, r.text
        assert errors == [], errors
    finally:
        ctx.close()
        srv.stop()
