"""UX gate step 3d (#60, owner 15.12): office set-up and reports, end to end, measured.

Real server identity, no demo identity: the owner signs in to the office (password + TOTP,
first with a mistyped code), adds a new cashier who gets a server-generated PIN, binds a new
till device to a register with a one-time code, and later reads the day's figures. The
cashier works on that device with the PIN only; the register comes from the server.

Chain (office 1280x800, till 1024x768):
office sign-in with a wrong code, then the right one -> "Lisa töötaja" with an empty name
(error), then the name, "Lisa ja genereeri PIN" tapped twice -> "Seo uus seade" with the till,
"Loo sidumiskood" tapped twice -> the new device enrols with the code, the cashier logs in with
the PIN, opens the drawer, sells 2 x Kohv + Latte in cash and closes on an exact count ->
the office reads the shift ("Vahetused") and closes the day, "Kinnita" tapped twice.

Every operator action goes through ``Op`` (taps on screen, characters typed). Each step has a
budget, so a regression that adds a tap fails. Hand-worked figures are checked on screen and on
the server: one new staff member, one usable code, one device, one sale, one Z.
``AXAR_UX_REPORT`` writes the count as JSON, ``AXAR_SHOT_DIR`` saves screenshots.

Hand figures (prices include 24 % VAT): 2 x Kohv 2,50 + Latte 3,80 = 8,80.
Float 50,00; expected 58,80; counted 58,80; variance 0,00.
"""

from __future__ import annotations

import json
import os
import time

import httpx
import pytest
from playwright.sync_api import expect

from axar_pos import auth
from conftest import Server
from test_cashier_ui import add, wait_quote
from test_server_auth import KEY, OWNER_PW, _bootstrap

REPORT = os.environ.get("AXAR_UX_REPORT")
SHOTS = os.environ.get("AXAR_SHOT_DIR")

GROSS, FLOAT = 880, 5000

# Budget per step: (taps, keys). Lower is better; raise only with a reason in the PR.
# A <select> counts as 2 taps (open, pick); a text field as 1 tap plus the characters typed.
BUDGET = {
    "office_login": (5, 35),       # user, password, code, Logi sisse; then only the new code (focused),
                                   # Logi sisse (tapped twice). Keys: 5 + 18 + 6 + 6
    "add_staff": (5, 4),           # Töötajad, Lisa töötaja, Lisa (empty name: error), name, Lisa (tapped twice)
    "bind_device": (4, 7),         # Seadmed, Seo uus seade, name, Loo sidumiskood (tapped twice)
    "till_enrol_login": (9, 19),   # code (read off the office screen), Seo seade, 6 PIN keys, Logi sisse
    "till_shift": (14, 10),        # Ava kassa, float, Ava; Kohv x2, Latte; Maksa, Kinnita, Järgmine;
                                   # Kassa, Sulge kassa, counted, Edasi, Kinnita
    "office_report": (3, 0),       # Vahetused, Sulge päev (Z), Kinnita (tapped twice)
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
        page.screenshot(path=os.path.join(SHOTS, f"office-{name}.png"))


def eur(cents: int) -> str:
    return f"{cents // 100},{cents % 100:02d} €"


@pytest.fixture
def setup_server(tmp_path):
    srv = Server(tmp_path, {"AXAR_POS_DEMO_IDENTITY": None, "AXAR_POS_SEED_DEMO": None,
                            "AXAR_POS_SECRET_KEY": KEY, "AXAR_POS_INPROCESS_WORKER": "1"},
                 before_start=_bootstrap)
    yield srv
    srv.stop()


def owner_api(srv, used_window):
    """A second owner session for the server-side checks at the end (a code not used yet)."""
    totp = auth.totp_at(srv.env["_TOTP"], max(used_window + 1, int(time.time()) // 30))
    r = httpx.post(f"{srv.base}/api/v1/auth/login", json={"tenant_id": "demo", "login": "owner",
                                                          "password": OWNER_PW, "totp": totp})
    assert r.status_code == 200, r.text
    h = {"Authorization": f"Bearer {r.json()['token']}"}
    return lambda path: httpx.get(f"{srv.base}{path}", headers=h)


def test_office_setup_and_reports_measured(browser, setup_server):
    srv = setup_server
    op = Op()
    errors: list[str] = []
    octx = browser.new_context(viewport={"width": 1280, "height": 800})
    office = octx.new_page()
    office.on("pageerror", lambda e: errors.append(f"office: {e}"))
    posts: list[str] = []                       # what the office actually sent (a double tap = one request)
    office.on("request", lambda r: posts.append(r.url.split("?")[0].removeprefix(srv.base))
              if r.method == "POST" else None)
    office.goto(f"{srv.base}/office/?tenant=demo")

    # 1. office sign-in: the first code is mistyped, the person corrects only the code
    op.step("office_login")
    op.type(office.locator("#login-user"), "owner")
    op.type(office.locator("#login-password"), OWNER_PW)
    window = int(time.time()) // 30
    right = auth.totp_at(srv.env["_TOTP"], window)
    wrong = f"{(int(right) + 1) % 1_000_000:06d}"
    op.type(office.locator("#login-totp"), wrong)
    op.tap(office.locator("#login-submit"))
    err = office.locator("#office-login-form [role=alert]")
    expect(err).to_contain_text("Vale kasutajanimi, parool või kood")     # Estonian, says what to do
    expect(err).to_be_in_viewport()                                        # on screen at 1280x800
    expect(office.locator("#office-who")).to_be_hidden()
    expect(office.locator("#login-password")).to_have_value(OWNER_PW)     # kept: only the code was wrong
    expect(office.locator("#login-totp")).to_have_value("")
    expect(office.locator("#login-totp")).to_be_focused()
    shot(office, "1-login-wrong-code")
    office.keyboard.type(right)                                            # focus is already on the code
    op.steps["office_login"]["keys"] += len(right)
    op.double(office.locator("#login-submit"))                             # one attempt, not two
    expect(office.locator("#office-who")).to_be_visible()
    op.done()

    # 2. a new cashier: empty name first, then the name; the save button tapped twice
    op.step("add_staff")
    op.tap(office.locator("#office-tab-staff"))
    op.tap(office.locator("#staff-create summary"))
    op.tap(office.locator("#staff-new-save"))
    expect(office.locator("#staff-create [role=status]")).to_contain_text("Sisesta nimi")
    op.type(office.locator("#staff-new-name"), "Liis")
    expect(office.locator("#staff-new-role")).to_have_value("cashier")  # the default needs no tap
    op.double(office.locator("#staff-new-save"))
    expect(office.locator("#staff-pin-once")).to_contain_text("Liis")
    pin = office.locator("#staff-pin-value").inner_text().strip()
    assert pin.isdigit() and len(pin) == 6
    expect(office.locator("#staff-list li", has_text="Liis")).to_have_count(1)
    expect(office.locator("#staff-list li", has_text="Liis")).to_contain_text("Kassad: Kassa 1")
    expect(office.locator("#office-body .state-box.error")).to_have_count(0)
    shot(office, "2-staff-pin-once")
    op.done()

    # 3. bind the new till device; the code button tapped twice
    op.step("bind_device")
    op.tap(office.locator("#office-tab-devices"))
    op.tap(office.locator("#device-create summary"))
    op.type(office.locator("#device-new-name"), "Kassa 1")
    op.double(office.locator("#device-new-save"))
    expect(office.locator("#device-code-once")).to_be_visible()
    code = office.locator("#device-code-value").inner_text().strip()
    expect(office.locator("#office-body .state-box.error")).to_have_count(0)
    shot(office, "3-device-code")
    op.done()

    # 4. the new device: code, then the cashier's PIN only; the register comes from the server
    tctx = browser.new_context(viewport={"width": 1024, "height": 768})
    till = tctx.new_page()
    till.on("pageerror", lambda e: errors.append(f"till: {e}"))
    till.goto(f"{srv.base}/one/")
    op.step("till_enrol_login")
    op.type(till.locator("#enroll-code"), code)   # read off the office screen; counted in keys
    op.tap(till.locator("#enroll-submit"))
    for k in pin:
        op.tap(till.locator(f'.pin-key[aria-label="{k}"]'))
    op.tap(till.locator('.pin-key[aria-label="Logi sisse"]'))
    expect(till.locator("#auth-screen")).to_be_hidden()
    op.done()

    # 5. the shift: open, one cash sale, close on an exact count
    op.step("till_shift")
    op.tap(till.locator("#open-drawer"))
    op.type(till.locator("#float-input"), "50,00")
    op.tap(till.locator("#confirm-open-drawer"))
    expect(till.locator("#drawer-status")).to_contain_text("avatud")
    for name in ("Kohv", "Kohv", "Latte"):
        op.tap(till.locator(f'#product-grid button[aria-label^="Lisa ostukorvi: {name},"]'))
    wait_quote(till)
    op.tap(till.locator("#pay-button"))
    expect(till.locator("#tender-input")).to_have_value("8,80")
    op.tap(till.locator("#confirm-payment"))
    op.tap(till.locator("#next-customer"))
    op.tap(till.locator("#drawer-menu"))
    op.tap(till.locator("#menu-close-drawer"))
    op.type(till.locator("#counted-input"), "58,80")
    op.tap(till.locator("#close-next"))
    op.tap(till.locator("#confirm-close"))
    expect(till.locator("#modal-content")).to_contain_text("Kassa suletud")
    op.done()

    # 6. the office reads the shift and closes the day; Kinnita tapped twice
    op.step("office_report")
    op.tap(office.locator("#office-tab-shifts"))
    shift = office.locator("#shift-list li")
    expect(shift).to_have_count(1)
    expect(shift).to_contain_text("Liis")
    for key, cents in (("float", FLOAT), ("sales", GROSS), ("expected", FLOAT + GROSS),
                       ("counted", FLOAT + GROSS), ("variance", 0)):
        expect(shift.locator(f'[data-fig="{key}"] dd')).to_contain_text(eur(cents))
    place = office.locator("#z-section .z-place").first
    loc = place.get_attribute("data-location")
    op.tap(office.locator(f"#z-close-{loc}"))
    op.double(office.locator(f"#z-confirm-{loc}"))
    z = office.locator("#closing-report")
    expect(z).to_contain_text("Z-aruanne nr 1")
    expect(z.locator('[data-row="count"] td')).to_have_text(["1"])
    expect(z.locator('[data-row="gross"] td')).to_have_text([eur(GROSS)])
    expect(office.locator("#office-body .state-box.error")).to_have_count(0)
    shot(office, "6-z-report")
    op.done()

    # server truth, independently of the screens
    get = owner_api(srv, window)
    staff = [s for s in get("/api/v1/admin/staff").json() if s["display_name"] == "Liis"]
    assert len(staff) == 1, staff
    devices = [d for d in get("/api/v1/admin/devices").json() if not d["revoked"]]
    assert len(devices) == 1, devices
    assert posts.count("/api/v1/auth/login") == 2, posts            # the wrong code, then the right one
    assert posts.count("/api/v1/admin/staff") == 1, posts
    assert posts.count("/api/v1/admin/enrollment-codes") == 1, posts
    assert posts.count("/api/v1/admin/day-closures") == 1, posts
    events = get("/api/v1/admin/auth-events?limit=200").json()
    count = lambda name, outcome="ok": sum(e["event"] == name and e["outcome"] == outcome for e in events)  # noqa: E731
    assert count("enroll_code.create") == 1, "a double tap must not leave a second, never shown code"
    assert count("staff.create") == 1
    assert count("login.password", "fail") == 1, "the double-tapped sign-in spent one attempt only"
    assert count("login.password") == 2                      # the browser's and this check's own
    day = office.locator("#shift-day").input_value()
    p = get(f"/api/v1/admin/day-closures/preview?location_id={loc}&business_date={day}").json()
    assert p["closure"]["z_no"] == 1
    drawers = get(f"/api/v1/admin/drawers?business_date={day}").json()["drawers"]
    assert [(d["cash_sales_cents"], d["expected_cents"], d["counted_cents"], d["variance_cents"])
            for d in drawers] == [(GROSS, FLOAT + GROSS, FLOAT + GROSS, 0)]

    result = {k: {**v, "budget": BUDGET[k]} for k, v in op.steps.items()}
    if REPORT:
        with open(REPORT, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=1)
    print(json.dumps(result, ensure_ascii=False))
    assert errors == [], errors
    for k, (taps, keys) in BUDGET.items():
        assert op.steps[k]["taps"] <= taps, (k, op.steps[k])
        assert op.steps[k]["keys"] <= keys, (k, op.steps[k])
    octx.close(); tctx.close()
