"""UX gate step 3b (#60, owner 15.12): the kitchen workflow, end to end, measured.

Three enrolled devices with real server identity (PIN only, register from the server):

* the till (1024x768, cashier Kati),
* the kitchen screen (1280x800, cook Liis, role ``kitchen``),
* the pickup display at the counter (1024x768).

Chain: the cook logs in -> a paid counter order (food + coffee) reaches the kitchen screen
live -> Alusta -> Märgi valmis (double tap) -> the number moves to "ready" on the pickup
display -> a mistaken "ready" is called back and finished again -> Välja antud clears the
number -> a table bill is sent to the kitchen -> marking it ready while the kitchen screen
is offline fails visibly for THAT ticket and one tap after reconnecting finishes it -> the
till's table card shows "Valmis – vii lauda".

Every operator action goes through ``Op`` (taps on screen, characters typed); each step
has a budget, so a regression that adds a tap fails. ``AXAR_UX_REPORT`` writes the count
as JSON, ``AXAR_SHOT_DIR`` saves screenshots.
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
from conftest import ROOT
from test_cashier_ui import wait_quote
from test_server_auth import OWNER_PW, auth_server  # noqa: F401  (fixture)

REPORT = os.environ.get("AXAR_UX_REPORT")
SHOTS = os.environ.get("AXAR_SHOT_DIR")

KATI, LIIS = "4829", "6153"   # test-only PINs (Kati from the auth_server fixture, Liis created here)

# Budget per step: (taps, keys). Lower is better; raise only with a reason in the PR.
BUDGET = {
    "cook_login": (5, 0),          # 4 PIN keys + "Logi sisse"; lands on the kitchen screen
    "counter_order": (4, 0),       # Võileib, Kohv, Maksa (exact cash prefilled), Kinnita
    "ticket_arrives": (0, 0),      # live on the kitchen screen, nobody refreshes
    "cook_start": (1, 0),          # Alusta
    "cook_ready": (1, 0),          # Märgi valmis (tapped twice by mistake: still one tap meant)
    "recall_mistake": (2, 0),      # Kutsu tagasi, Märgi valmis
    "hand_over": (1, 0),           # Välja antud
    "table_send": (4, 0),          # Lauad, Laud 01, Päevasupp, Saada kööki
    "table_ready_offline": (2, 0),  # Märgi valmis (fails, offline), Märgi valmis again (online)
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

    def pin(self, page, pin):
        for k in pin:
            self.tap(page.locator(f'.pin-key[aria-label="{k}"]'))
        self.tap(page.locator('.pin-key[aria-label="Logi sisse"]'))

    def done(self):
        s = self.steps[self.cur]
        s["ms"] = round((time.perf_counter() - s.pop("t0")) * 1000)


def shot(page, name):
    if SHOTS:
        page.screenshot(path=os.path.join(SHOTS, f"kitchen-{name}.png"))


def owner_headers(srv):
    totp = auth.totp_at(srv.env["_TOTP"], int(time.time()) // 30 + 1)   # the fixture used the current window
    r = httpx.post(f"{srv.base}/api/v1/auth/login", json={"tenant_id": "demo", "login": "owner",
                                                          "password": OWNER_PW, "totp": totp})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def add_cook(srv):
    """Office task (not counted): a kitchen-only employee with a PIN and the place's tills."""
    h = owner_headers(srv)
    r = httpx.post(f"{srv.base}/api/v1/admin/staff", headers=h,
                   json={"display_name": "Liis", "pin": LIIS, "roles": [{"role": "kitchen"}]})
    assert r.status_code == 201, r.text
    regs = [x["id"] for x in httpx.get(f"{srv.base}/api/v1/admin/registers", headers=h).json()]
    g = httpx.put(f"{srv.base}/api/v1/admin/staff/{r.json()['id']}/registers", headers=h, json={"register_ids": regs})
    assert g.status_code == 200, g.text


def enroll_code(srv, register, name):
    out = subprocess.run([sys.executable, "-m", "axar_pos.cli", "enroll-code", "--tenant", "demo",
                          "--location", "POOD1", "--register", register, "--name", name],
                         cwd=ROOT, env=srv.env, check=True, capture_output=True, text=True)
    return out.stdout.strip().rsplit(" ", 1)[1]


def device(browser, srv, register, name, size, errors):
    ctx = browser.new_context(viewport=size)
    page = ctx.new_page()
    page.on("pageerror", lambda e: errors.append(f"{name}: {e}"))
    page.goto(f"{srv.base}/one/")
    page.fill("#enroll-code", enroll_code(srv, register, name))   # one-time enrolment (office task)
    page.click("#enroll-submit")
    expect(page.locator("#auth-title")).to_have_text("Sisselogimine")
    return page


def pin_login(page, pin):
    """Not counted (the till and pickup display are logged in before the measured flow)."""
    for k in pin:
        page.click(f'.pin-key[aria-label="{k}"]')
    page.click('.pin-key[aria-label="Logi sisse"]')
    expect(page.locator("#auth-screen")).to_be_hidden()


def server_tickets(page):
    """The kitchen screen's own session asks the server (POS realm; the office cannot)."""
    return page.evaluate("""async () => {
      const h = { 'X-Device-Token': localStorage.getItem('axar.one.device.v1'),
                  Authorization: 'Bearer ' + sessionStorage.getItem('axar.one.session.v1') };
      const r = await fetch('/api/v1/kitchen/tickets', { headers: h });
      return { status: r.status, body: await r.json() };
    }""")


def test_kitchen_workflow_end_to_end_within_tap_budget(browser, auth_server):  # noqa: F811
    srv = auth_server
    add_cook(srv)
    errors: list[str] = []
    till = device(browser, srv, "KASSA1", "Kassa 1", {"width": 1024, "height": 768}, errors)
    kitchen = device(browser, srv, "KASSA2", "Köögiekraan", {"width": 1280, "height": 800}, errors)
    board = device(browser, srv, "KASSA1", "Väljastusekraan", {"width": 1024, "height": 768}, errors)
    ready_posts: list[str] = []
    kitchen.on("request", lambda r: ready_posts.append(r.url)
               if r.method == "POST" and r.url.endswith("/ready") else None)

    pin_login(till, KATI)
    till.click("#open-drawer"); till.click("#confirm-open-drawer")
    expect(till.locator("#drawer-status")).to_contain_text("avatud")
    pin_login(board, KATI)
    board.click('[data-mode="pickup"]')
    expect(board.locator("#pickup-preparing li")).to_have_text(["—"])
    op = Op()

    # -- the cook logs in: the kitchen screen, not a till the cook cannot sell on ------
    op.step("cook_login")
    op.pin(kitchen, LIIS)
    expect(kitchen.locator("#cashier-name")).to_have_text("Liis")
    kitchen.locator("#kds-grid, #product-grid").first.wait_for()
    if kitchen.locator("#kds-grid").count() == 0:     # before the fix: landed on "Kiirmüük"
        op.tap(kitchen.locator('[data-mode="kitchen"]'))
    expect(kitchen.locator("#kds-grid")).to_contain_text("Köögipileteid pole.")
    expect(kitchen.locator('[data-mode="kitchen"]')).to_have_attribute("aria-current", "page")
    op.done()
    # The cook has no sale or table rights: those views are not offered at all.
    expect(kitchen.locator('.nav-item[data-mode="express"]')).to_be_hidden()
    expect(kitchen.locator('.nav-item[data-mode="tables"]')).to_be_hidden()
    expect(kitchen.locator('.nav-item[data-mode="pickup"]')).to_be_visible()
    shot(kitchen, "1-empty")

    # -- a paid counter order -------------------------------------------------------
    op.step("counter_order")
    op.tap(till.locator('#product-grid button[aria-label^="Lisa ostukorvi: Võileib,"]'))
    op.tap(till.locator('#product-grid button[aria-label^="Lisa ostukorvi: Kohv,"]'))
    wait_quote(till)
    expect(till.locator("#kitchen-hint")).to_contain_text("köögile ja baarile")
    op.tap(till.locator("#pay-button"))
    expect(till.locator("#tender-input")).to_have_value("7,50")   # 7,49 rounded to 5 cents for cash
    op.tap(till.locator("#confirm-payment"))
    expect(till.locator("#order-number")).to_have_text("#1")
    expect(till.locator("#kitchen-sent")).to_contain_text("saadeti kööki ja baari")
    op.done()

    op.step("ticket_arrives")
    card = kitchen.locator('.ticket[data-ticket="1"]')
    expect(card).to_contain_text("Tellimus #1", timeout=10_000)
    expect(card).to_contain_text("1 × Võileib")
    expect(card).to_contain_text("1 × Kohv")
    expect(board.locator("#pickup-preparing li")).to_have_text(["1"], timeout=10_000)
    op.done()

    op.step("cook_start")
    op.tap(card.locator(".ticket-start"))
    expect(card).to_have_attribute("data-status", "in_progress")
    expect(card).to_contain_text("TÖÖS")
    op.done()

    # error point 1: a double tap on "ready" = one ready
    op.step("cook_ready")
    card.locator(".ticket-ready").dblclick()
    op.steps["cook_ready"]["taps"] += 1          # the cook meant one tap
    expect(card).to_have_attribute("data-status", "ready")
    expect(board.locator("#pickup-ready li")).to_have_text(["1"], timeout=10_000)
    expect(board.locator("#pickup-preparing li")).to_have_text(["—"])
    op.done()
    shot(kitchen, "2-ready")
    assert len(ready_posts) == 1, ready_posts

    # error point 2: "ready" by mistake -> back on the screen, then ready again
    op.step("recall_mistake")
    op.tap(card.locator(".ticket-recall"))
    expect(card).not_to_have_attribute("data-status", "ready")
    expect(board.locator("#pickup-ready li")).to_have_text(["—"], timeout=10_000)
    op.tap(card.locator(".ticket-ready"))
    expect(card).to_have_attribute("data-status", "ready")
    expect(board.locator("#pickup-ready li")).to_have_text(["1"], timeout=10_000)
    op.done()

    op.step("hand_over")
    op.tap(card.locator(".ticket-served"))
    expect(card).to_contain_text("VÄLJA ANTUD")
    expect(card.locator(".ticket-recall")).to_have_count(0)
    expect(board.locator("#pickup-ready li")).to_have_text(["—"], timeout=10_000)
    op.done()

    # -- a table bill -----------------------------------------------------------------
    till.click("#next-customer")
    op.step("table_send")
    op.tap(till.locator('[data-mode="tables"]'))
    op.tap(till.locator("#table-grid .table-card", has_text="Laud 01"))
    op.tap(till.locator('#product-grid button[aria-label^="Lisa ostukorvi: Päevasupp,"]'))
    wait_quote(till)
    expect(till.locator("#send-button")).to_contain_text("Saada kööki (1)")
    op.tap(till.locator("#send-button"))
    expect(till.locator("#order-message")).to_contain_text("Köögipilet #2 saadetud")
    op.done()

    table_card = kitchen.locator('.ticket[data-ticket="2"]')
    expect(table_card).to_contain_text("Laud 01 · #2", timeout=10_000)
    expect(table_card).to_contain_text("1 × Päevasupp")

    # error point 3: the kitchen screen loses the network while marking ready
    op.step("table_ready_offline")
    kitchen.context.set_offline(True)
    op.tap(table_card.locator(".ticket-ready"))
    alerts = kitchen.locator("#kds-grid .pay-state.error")        # the list may say too that it can not be loaded: also true
    err = alerts.filter(has_text="Pilet #2")
    expect(err).to_have_count(1)                                  # says WHICH ticket failed …
    expect(err).to_contain_text("ei märgitud valmis")             # … and that it is NOT ready
    expect(table_card).to_have_attribute("data-status", "new")
    expect(table_card.locator(".ticket-ready")).to_be_enabled()   # the retry is the same button
    shot(kitchen, "3-offline-error")
    kitchen.context.set_offline(False)
    op.tap(table_card.locator(".ticket-ready"))
    expect(table_card).to_have_attribute("data-status", "ready")
    expect(alerts).to_have_count(0, timeout=10_000)               # no stale error after success
    op.done()

    # The waiter's till sees the food is ready without asking anyone.
    expect(till.locator("#table-grid .table-card", has_text="Laud 01")).to_contain_text(
        "Valmis – vii lauda", timeout=10_000)
    shot(till, "4-table-ready")

    # -- independent check: the server has exactly the two tickets, in the right state --
    r = server_tickets(kitchen)
    assert r["status"] == 200, r
    tickets = {t["ticket_no"]: t for t in r["body"]}
    assert sorted(tickets) == [1, 2], tickets
    assert tickets[1]["status"] == "served" and tickets[1]["express"] is True, tickets[1]
    assert tickets[2]["status"] == "ready" and tickets[2]["table_name"] == "Laud 01", tickets[2]
    assert sorted((ln["name"], ln["station"]) for ln in tickets[1]["lines"]) == [("Kohv", "bar"), ("Võileib", "kitchen")]

    report = dict(op.steps)
    print(json.dumps(report, indent=1))
    if REPORT:
        with open(REPORT, "w", encoding="utf-8") as f:
            json.dump({"viewports": {"till": "1024x768", "kitchen": "1280x800", "pickup": "1024x768"},
                       "steps": report, "budget": BUDGET}, f, indent=1)
    assert errors == [], errors
    over = {k: (report[k]["taps"], report[k]["keys"], b) for k, b in BUDGET.items()
            if report[k]["taps"] > b[0] or report[k]["keys"] > b[1]}
    assert not over, f"over the tap budget (taps, keys, budget): {over}"
    for p in (till, kitchen, board):
        p.context.close()


def test_waiter_sees_no_drawer_button_and_is_told_who_opens_the_till(browser, auth_server):  # noqa: F811
    """A waiter may sell and run tables but not open or close the till (server: ``drawer``).
    Before: "Ava kassa" was offered and failed on the server."""
    srv = auth_server
    h = owner_headers(srv)
    r = httpx.post(f"{srv.base}/api/v1/admin/staff", headers=h,
                   json={"display_name": "Toomas", "pin": "2864", "roles": [{"role": "waiter"}]})
    assert r.status_code == 201, r.text
    regs = [x["id"] for x in httpx.get(f"{srv.base}/api/v1/admin/registers", headers=h).json()]
    assert httpx.put(f"{srv.base}/api/v1/admin/staff/{r.json()['id']}/registers", headers=h,
                     json={"register_ids": regs}).status_code == 200
    errors: list[str] = []
    page = device(browser, srv, "KASSA1", "Kassa 1", {"width": 1024, "height": 768}, errors)
    pin_login(page, "2864")
    expect(page.locator("#product-grid .product").first).to_be_visible()     # a seller starts on the sale view
    expect(page.locator("#open-drawer")).to_have_count(0)
    expect(page.locator("#quote-state")).to_have_text("Vahetus on suletud. Selle avab kassapidaja või juhataja.")
    for mode in ("express", "tables", "kitchen", "pickup", "manager"):       # manager view: sales list (sales.read)
        expect(page.locator(f'.nav-item[data-mode="{mode}"]')).to_be_visible()
    assert errors == [], errors
    page.context.close()


@pytest.mark.parametrize("size", [(1280, 800), (390, 844)], ids=["screen", "phone"])
def test_a_cook_starts_and_ends_work_on_the_kitchen_screen(browser, auth_server, size):  # noqa: F811
    """F184: the clock is in "Vahetus", which was offered only to those who sell. A cook gets it with nothing else in it."""
    add_cook(auth_server)
    errors: list[str] = []
    page = device(browser, auth_server, "KASSA2", "Köögiekraan", {"width": size[0], "height": size[1]}, errors)
    asked: list[str] = []
    page.on("request", lambda r: asked.append(f"{r.method} {httpx.URL(r.url).path}"))
    pin_login(page, LIIS)
    expect(page.locator('[data-mode="kitchen"]')).to_have_attribute("aria-current", "page")
    expect(page.locator("#announcer")).not_to_contain_text("role")        # nothing was asked that a cook is refused
    page.click("#guide-button")
    expect(page.locator("#guide-panel").get_by_text("Lukusta kassa")).to_be_visible()
    expect(page.locator("#guide-panel").get_by_text("Tagastus")).to_have_count(0)     # nothing to refund for a cook
    page.reload()                                                         # the guide is gone, the cook is still signed in
    expect(page.locator("#kds-grid")).to_be_visible()

    page.click('[data-mode="manager"]')
    start = page.locator("#clock-start")
    expect(start).to_be_visible()
    for other in ("#report", "#close-drawer", "#sales-list", "#receipt-lookup"):
        expect(page.locator(other)).to_have_count(0)
    asked.clear()
    start.dblclick()
    expect(page.locator("#clock-end")).to_be_visible()
    expect(page.locator("#people-clock")).to_contain_text("Tööl")
    assert asked.count("POST /api/v1/people/punches") == 1, asked
    assert not [a for a in asked if "/reports/" in a or a.endswith(("/sales", "/drawer"))], asked
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    pause, end = (page.locator(f"#clock-{k}").bounding_box() for k in ("break_start", "end"))
    assert end["x"] - pause["x"] - pause["width"] >= 8 or end["y"] - pause["y"] - pause["height"] >= 8, (pause, end)
    shot(page, f"cook-clock-{size[0]}")

    # the clock does not become the cook's first screen: the tickets are there after the next sign-in
    page.locator("#lock-button:visible, #lock-top:visible").first.click()
    pin_login(page, LIIS)
    expect(page.locator('[data-mode="kitchen"]')).to_have_attribute("aria-current", "page")
    page.click('[data-mode="manager"]')
    page.wait_for_timeout(1200)                          # the clock counts whole seconds; a shift is longer than one
    page.click("#clock-end")
    expect(page.locator("#clock-start")).to_be_visible()
    assert errors == []


def test_a_clock_press_without_an_answer_is_the_first_thing_after_the_next_sign_in(browser, auth_server):  # noqa: F811
    """The kitchen screen says nothing about it, so a cook could work a whole day off the clock."""
    add_cook(auth_server)
    page = device(browser, auth_server, "KASSA2", "Köögiekraan", {"width": 1280, "height": 800}, [])
    pin_login(page, LIIS)
    page.click('[data-mode="manager"]')
    expect(page.locator("#clock-start")).to_be_visible()

    def lose(route):
        if route.request.method != "POST":
            return route.fallback()
        route.fetch()                                          # the server has it, the till never hears
        return route.abort()
    page.route("**/api/v1/people/punches", lose)
    page.click("#clock-start")
    expect(page.locator("#clock-refresh")).to_be_visible()
    page.unroute("**/api/v1/people/punches")
    page.click("#lock-button")
    pin_login(page, LIIS)
    expect(page.locator("#people-clock")).to_contain_text("Eelmise toimingu vastus on kontrollimata.")
    page.click("#clock-retry")
    expect(page.locator("#clock-end")).to_be_visible()
    page.click("#lock-button")
    pin_login(page, LIIS)
    expect(page.locator('[data-mode="kitchen"]')).to_have_attribute("aria-current", "page")
    punches = page.evaluate("""async () => (await (await fetch('/api/v1/people/punches', { headers: {
        'X-Device-Token': localStorage.getItem('axar.one.device.v1'),
        Authorization: 'Bearer ' + sessionStorage.getItem('axar.one.session.v1') } })).json()).status""")
    assert punches == "working"
