"""F213: a manager's PIN is changed by the owner or by that manager. The manager of one place has no staff view and does it
behind their own name; the manager of the whole company sees why the button is missing at a colleague."""

import os
import time

import httpx
import pytest
from playwright.sync_api import expect
from test_server_auth import OWNER_PW, auth_server, login, till  # noqa: F401 - fixtures

from axar_pos import auth

PW = "synthetic-manager-password-123"


def _sign_in(page, base, user, password, code):
    page.goto(base + "/office/")
    for field, value in (("tenant", "demo"), ("user", user), ("password", password), ("totp", code)):
        page.fill(f"#login-{field}", value)
    page.click("#login-submit")
    expect(page.locator("#office-logout")).to_be_visible()


@pytest.mark.parametrize("width,height", [(1280, 800), (1024, 768), (390, 844)])
def test_a_manager_changes_their_own_pin_and_no_colleagues(browser, till, auth_server, width, height):  # noqa: F811
    base = auth_server.base
    step = int(time.time()) // 30
    r = httpx.post(base + "/api/v1/auth/login", json={"tenant_id": "demo", "login": "owner", "password": OWNER_PW,
                                                     "totp": auth.totp_at(auth_server.env["_TOTP"], step + 1)})
    assert r.status_code == 200, r.text
    h = {"Authorization": f"Bearer {r.json()['token']}"}
    every = httpx.get(base + "/api/v1/admin/registers", headers=h).json()
    loc = every[0]["location"]["id"]                                       # where the till of the fixture stands
    regs = [x["id"] for x in every if x["location"]["id"] == loc]

    def person(name, user, where):
        got = httpx.post(base + "/api/v1/admin/staff", headers=h, json={
            "display_name": name, "roles": [{"role": "manager", "location_id": where}], "register_ids": regs, "generate_pin": True})
        assert got.status_code == 201, got.text
        key = httpx.put(f"{base}/api/v1/admin/staff/{got.json()['id']}/credentials", headers=h, json={"login": user, "password": PW})
        assert key.status_code == 200, key.text
        return got.json()["id"], got.json()["pin"], key.json()["totp_secret"]

    mart, old, mart_key = person(f"Mart {width}", f"mart{width}", loc)
    _, _, liis_key = person(f"Liis {width}", f"liis{width}", None)

    login(till, "Mart", old)                                              # a till stands open with the old PIN
    expect(till.locator("#cashier-name")).to_have_text(f"Mart {width}")

    ctx = browser.new_context(viewport={"width": width, "height": height})
    page = ctx.new_page()
    _sign_in(page, base, f"mart{width}", PW, auth.totp_at(mart_key, step))
    expect(page.locator("#office-tab-staff")).to_have_count(0)
    page.click("#own-pin-open")
    expect(page.locator("#own-pin")).to_contain_text("Uus PIN lukustab kassad, mille oled vanaga avanud.")     # said before the press
    path = "**/api/v1/admin/staff/*/pin/generate"

    def lose(route):                                                       # the server has made a PIN nobody gets to see
        assert route.fetch().status == 200
        route.abort()

    page.route(path, lose)
    page.click("#own-pin-make")
    expect(page.locator("#own-pin")).to_contain_text("Vajuta uuesti")
    expect(page.locator("#own-pin-value")).to_have_count(0)
    page.unroute(path)
    page.click("#own-pin-make")                                            # a new one, which opens the till below
    pin = page.locator("#own-pin-value").inner_text()
    assert pin.isdigit() and len(pin) == 4 and pin != old
    expect(page.locator("#own-pin-make")).to_be_hidden()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if os.environ.get("SHOTS"):
        page.screenshot(path=f"{os.environ['SHOTS']}/mp-{width}-1.png")
    page.click("#own-pin-close")
    expect(page.locator("#own-pin")).to_have_count(0)                     # and the PIN with it
    assert pin not in page.locator("body").inner_text()
    expect(page.locator("#own-pin-open")).to_be_focused()
    expect(till.locator("#auth-title")).to_have_text("Sisselogimine", timeout=30_000)      # F197: nobody goes on with the old one
    login(till, "Mart", old)
    expect(till.locator("#auth-content .dialog-error")).to_have_text("Vale PIN.")
    login(till, "Mart", pin)
    expect(till.locator("#cashier-name")).to_have_text(f"Mart {width}")

    page.click("#office-logout")
    _sign_in(page, base, f"liis{width}", PW, auth.totp_at(liis_key, step))
    if page.locator("#office-menu-open").is_visible():
        page.click("#office-menu-open")
    page.click("#office-tab-staff")
    row = page.locator(f'li[data-staff="{mart}"]')
    expect(row.locator(".staff-pin-whose")).to_have_text("Juhataja PIN-i muudab ainult omanik või juhataja ise, töölt lahkunuks märgib ta omanik.")
    expect(row.locator(".staff-gen-pin, .staff-deactivate")).to_have_count(0)
    expect(page.locator("#staff-list li", has_text="Omanik").filter(has_text="omanik · kõik kohad").locator(".staff-pin-whose")).to_have_text(
        "Omaniku andmeid muudab ainult omanik.")
    expect(page.locator(f'li[data-staff="{auth_server.staff["Kati"]}"] .staff-gen-pin')).to_be_visible()
    expect(page.locator(f'li[data-staff="{auth_server.staff["Kati"]}"] .staff-deactivate')).to_be_visible()
    assert page.locator("#staff-new-role option").all_text_contents() == ["kassapidaja", "teenindaja", "köök"]
    row.locator(".staff-change-open").click()
    expect(page.locator(".staff-change-role")).to_be_disabled()
    expect(page.locator("#staff-change")).to_contain_text("Juhataja rolli ja kohta muudab ainult omanik.")
    page.fill("#staff-change-name", f"Mart Mets {width}")                 # a name is still corrected here
    page.click("#staff-change-save")
    expect(row.locator(".staff-name")).to_have_text(f"Mart Mets {width}")
    if os.environ.get("SHOTS"):
        row.locator(".staff-change-open").click()
        row.scroll_into_view_if_needed()
        page.screenshot(path=f"{os.environ['SHOTS']}/mp-{width}-2.png")
    ctx.close()
