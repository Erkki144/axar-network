"""UX gate step 4c (owner 15.12, #60): the PIN screen recovers from a lost connection on its own.

P1: when the till was locked (or a session ended) while the server could not be reached, the PIN
    screen showed only "Serveriga ei saanud ühendust" - no keypad, no button, no retry. The till
    stayed dead after the server came back; only a page reload (not possible on a kiosk till)
    brought it back. Now the reason stays with a "Proovi uuesti" button, the till retries every
    5 s and at once on the browser's `online` event, and the keypad returns untouched.
P2: a PIN typed during an outage said only "Võrguühendus puudub." It now also says the PIN was not
    checked, and the field keeps the focus for the next try.
Measured at 1024x768 on the real server with real identity (device enrolment + PIN only)."""

from __future__ import annotations

import time

import httpx
from playwright.sync_api import expect

from test_cashier_ui import add, open_drawer, pay
from test_server_auth import auth_server, login, till  # noqa: F401  (fixtures)


def _sales(page, srv):
    """Sales as the logged-in till sees them (device token + staff session; no secrets printed)."""
    h = {"X-Device-Token": page.evaluate("localStorage.getItem('axar.one.device.v1')"),
         "Authorization": f"Bearer {page.evaluate('sessionStorage.getItem(\"axar.one.session.v1\")')}"}
    r = httpx.get(f"{srv.base}/api/v1/sales", headers=h)
    assert r.status_code == 200, r.status_code
    return r.json()


def test_till_locked_during_an_outage_comes_back_to_the_keypad_on_its_own(till, auth_server):
    p = till
    login(p, "Kati", "4829")
    expect(p.locator("#auth-screen")).to_be_hidden()

    asked: list[float] = []
    p.on("request", lambda r: asked.append(time.monotonic()) if r.url.endswith("/api/v1/auth/device") else None)
    p.route("**/api/**", lambda r: r.abort())
    p.click("#lock-button")                                   # the cashier locks while the WiFi is down

    err = p.locator("#pin-load-error")
    expect(err).to_contain_text("Serveriga ei saanud ühendust")
    expect(err).to_contain_text("proovib ise uuesti")
    expect(p.locator("#auth-title")).to_have_text("Sisselogimine")
    retry = p.locator("#pin-retry")
    expect(retry).to_be_visible()                             # was: no button at all
    box = retry.bounding_box()
    assert box and box["height"] >= 48, box                   # till touch target
    expect(p.locator("#auth-content")).not_to_contain_text("4829")

    retry.click()                                             # still down: an honest answer again
    expect(err).to_contain_text("Serveriga ei saanud ühendust")
    expect(retry).to_be_enabled()
    expect(p.locator("#pin-input")).to_have_count(0)

    n0 = len(asked)
    p.wait_for_timeout(11000)                                 # outage: retries on its own, no hammering
    assert 1 <= len(asked) - n0 <= 4, len(asked) - n0

    p.unroute("**/api/**")                                    # server back; nobody touches the till
    t0 = time.monotonic()
    expect(p.locator("#pin-input")).to_be_visible(timeout=9000)
    assert time.monotonic() - t0 < 9
    expect(p.locator("#pin-load-error")).to_have_count(0)
    expect(p.locator("#device-where")).to_contain_text("Kassa 1")

    login(p, "Mart", "7351")                                  # the next shift logs in and sells
    expect(p.locator("#auth-screen")).to_be_hidden()
    expect(p.locator("#cashier-name")).to_have_text("Mart")
    open_drawer(p)
    add(p, "Kohv")
    pay(p, "5,00")
    expect(p.locator("#change-due")).to_have_text("Tagasi 2,50 €")
    rows = _sales(p, auth_server)
    assert len(rows) == 1 and rows[0]["total_cents"] == 250


def test_browser_back_online_shows_the_keypad_at_once(till, auth_server):
    p = till
    login(p, "Kati", "4829")
    expect(p.locator("#auth-screen")).to_be_hidden()
    p.context.set_offline(True)
    p.click("#lock-button")
    expect(p.locator("#pin-retry")).to_be_visible()
    p.context.set_offline(False)                              # `online` event: no 5 s wait needed
    expect(p.locator("#pin-input")).to_be_visible(timeout=2500)
    login(p, "Kati", "4829")
    expect(p.locator("#auth-screen")).to_be_hidden()
    expect(p.locator("#cashier-name")).to_have_text("Kati")


def _first_fails(page, path):
    """The browser says `online` before the network really carries: the first request after it still fails."""
    left = [1]

    def once(route):
        if left[0]:
            left[0] = 0
            route.abort()
        else:
            route.continue_()

    page.route(path, once)
    return left


def test_the_network_comes_a_moment_after_the_browser_says_online(till, auth_server):
    """F215: one try at once and then 5 s of "ei saanud ühendust", though the connection was back."""
    p = till
    login(p, "Kati", "4829")
    expect(p.locator("#auth-screen")).to_be_hidden()
    p.context.set_offline(True)
    p.click("#lock-button")
    expect(p.locator("#pin-retry")).to_be_visible()
    left = _first_fails(p, "**/api/v1/auth/device")
    p.context.set_offline(False)
    expect(p.locator("#pin-input")).to_be_visible(timeout=3000)
    assert left == [0]
    login(p, "Kati", "4829")
    expect(p.locator("#auth-screen")).to_be_hidden()


def test_a_till_still_loading_comes_back_a_moment_after_online(till, auth_server):
    p = till
    p.route("**/api/v1/registers", lambda r: r.abort())
    login(p, "Kati", "4829")
    expect(p.locator("#boot-retry")).to_be_visible()
    p.context.set_offline(True)
    p.unroute("**/api/v1/registers")
    left = _first_fails(p, "**/api/v1/registers")
    p.context.set_offline(False)
    expect(p.locator("#product-grid .product").first).to_be_visible(timeout=3500)
    assert left == [0]


def test_pin_typed_during_an_outage_is_not_checked_and_works_after(till, auth_server):
    p = till
    posts: list[str] = []
    p.on("request", lambda r: posts.append(r.method) if r.url.endswith("/api/v1/auth/pin-login") else None)
    p.route("**/api/v1/auth/pin-login", lambda r: r.abort())
    login(p, "Kati", "4829")
    msg = p.locator("#auth-content .dialog-error")
    expect(msg).to_contain_text("Võrguühendus puudub.")
    expect(msg).to_contain_text("PIN-i ei kontrollitud")
    expect(msg).not_to_contain_text("Vale PIN")                # not blamed on the cashier
    expect(p.locator("#pin-input")).to_have_value("")
    expect(p.locator("#pin-input")).to_be_focused()
    expect(p.locator("#pin-submit")).to_be_enabled()
    assert posts == ["POST"]                                   # one tap = one attempt

    p.unroute("**/api/v1/auth/pin-login")
    login(p, "Kati", "4829")
    expect(p.locator("#auth-screen")).to_be_hidden()
    expect(p.locator("#cashier-name")).to_have_text("Kati")
    assert posts == ["POST", "POST"]


def test_slow_login_double_tap_sends_one_login(till, auth_server):
    p = till
    posts: list[str] = []

    def slow(route):
        posts.append(route.request.method)
        time.sleep(1.2)
        route.continue_()

    p.route("**/api/v1/auth/pin-login", slow)
    for k in "4829":
        p.click(f'.pin-key[aria-label="{k}"]')
    p.evaluate("""() => { const ok = document.querySelector('.pin-key.ok');
                         ok.click(); ok.click(); document.getElementById('pin-submit').click(); }""")
    expect(p.locator("#auth-screen")).to_be_hidden(timeout=8000)
    assert posts == ["POST"], posts
