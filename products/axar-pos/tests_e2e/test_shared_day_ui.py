"""One restaurant day, worked by its people on ONE database (#410).

Owner Mari sets the company up; Mart runs place A (Kesklinn) and nothing else; cook Liis, waiter Toomas and cashier
Kati work there on registered devices; Piret sells in place B (Sadam), so that everybody's view can be checked
against another place. The script of the day and the numbers it must give are in ``shared_day_oracle.py``, which
knows nothing of the product.

The server runs the real application with a clock the test can move, so that eight hours of work are eight hours.
Everybody signs in again after a longer pause, as the idle limits demand.

``AXAR_UX_REPORT=<file>`` writes the presses and fields of each measured job as JSON.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
from playwright.sync_api import expect
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

import shared_day_oracle as oracle
from axar_pos import auth
from conftest import ROOT, Server, _not_across_midnight
from shared_day_oracle import DAY, LEMONADE, SOUP
from test_cashier_ui import add, drawer_action, open_drawer, wait_quote
from test_golden_journey_ui import CODE, KEY, OWNER_PW, _new_product, _post_count, _recipe
from test_server_auth import login

TALLINN = ZoneInfo("Europe/Tallinn")
STAFF_PW = "synthetic-shared-day-1"
P = "/api/v1/admin/people"

# The product as it is; only the time comes from the test.
LAUNCH = """
import os, uvicorn
from datetime import datetime, timedelta, timezone
from axar_pos.api import create_app
from axar_pos.config import Settings
def clock():
    kind, value = open(os.environ['SHARED_DAY_CLOCK'], encoding='ascii').read().split()
    if kind == 'still': return datetime.fromisoformat(value)
    return datetime.now(timezone.utc) + timedelta(seconds=float(value))
settings = Settings.from_env()
settings.clock = clock
uvicorn.run(create_app(settings), host='127.0.0.1', port=int(os.environ['SHARED_DAY_PORT']), log_level='warning',
            timeout_keep_alive=75)
"""


class Clock:
    def __init__(self, path: Path):
        self.path, self.offset = path, 0.0
        self.day = datetime.now(TALLINN).date()

    def _write(self, text):
        new = self.path.with_suffix(".new")
        new.write_text(text, encoding="ascii")
        os.replace(new, self.path)                     # the server never reads half a file

    def moment(self, hhmm):
        return datetime.combine(self.day, datetime.strptime(hhmm, "%H:%M").time(), TALLINN).astimezone(timezone.utc)

    def now(self):
        return datetime.now(timezone.utc) + timedelta(seconds=self.offset)

    def at(self, hhmm):
        """It is now this time of the day, and time goes on."""
        offset = (self.moment(hhmm) - datetime.now(timezone.utc)).total_seconds()
        assert offset > self.offset or not self.path.exists(), f"the day may not go back to {hhmm}"
        self.offset = offset
        self._write(f"runs {offset}")

    @contextlib.contextmanager
    def exactly(self, hhmm):
        """What is pressed now happens at this very second: paid time can then be worked out on paper."""
        self.at(hhmm)
        self._write(f"still {self.moment(hhmm).isoformat()}")
        yield
        self.offset = (self.moment(hhmm) - datetime.now(timezone.utc)).total_seconds() + 1
        self._write(f"runs {self.offset}")


class DayServer(Server):
    def start(self):
        self.env["SHARED_DAY_PORT"] = str(self.port)
        self.proc = subprocess.Popen([sys.executable, "-c", LAUNCH], cwd=ROOT, env=self.env)
        for _ in range(200):
            with contextlib.suppress(httpx.HTTPError):
                if httpx.get(f"{self.base}/health", timeout=1).status_code == 200:
                    return
            time.sleep(0.1)
        self.stop()
        raise RuntimeError("the server did not start")


class Hand:
    """What a person does on a screen, counted: a press (also a tapped digit or a tick) or a filled / chosen field."""

    def __init__(self, page):
        self.page, self.presses, self.fields = page, 0, 0

    def _at(self, where):
        return self.page.locator(where) if isinstance(where, str) else where

    def press(self, where, times=1):
        for _ in range(times):
            self._at(where).click()
        self.presses += times

    def twice(self, where):
        """A nervous double press; the person meant one."""
        self._at(where).dblclick()
        self.presses += 1

    def fill(self, where, value):
        self._at(where).fill(value)
        self.fields += 1

    def choose(self, where, **what):
        self._at(where).select_option(**what)
        self.fields += 1


class Day:
    """The database, the clock, the people and what they learned (PINs, keys, ids)."""

    def __init__(self, browser, srv, clock):
        self.browser, self.srv, self.clock = browser, srv, clock
        self.errors, self.effort = [], {}
        self.pin, self.secret, self.used, self.staff, self.place, self.device = {}, {}, {}, {}, {}, {}
        self.tenant = None

    def page(self, width=1280, height=900):
        page = self.browser.new_context(viewport={"width": width, "height": height}).new_page()
        page.set_default_timeout(12_000)
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        return page

    def code(self, who):
        """The six digits. One code works once, so a second sign-in within the half minute takes the next one."""
        step = max(int(self.clock.now().timestamp()) // 30, self.used.get(who, 0) + 1)
        self.used[who] = step
        return auth.totp_at(self.secret[who], step)

    def office_sign_in(self, page, who):
        page.fill("#login-user", who.lower())
        page.fill("#login-password", OWNER_PW if who == "Mari" else STAFF_PW)
        page.fill("#login-totp", self.code(who))
        page.click("#login-submit")
        expect(page.locator("#office-who")).to_contain_text(who)

    @contextlib.contextmanager
    def office(self, who, width=1280):
        """A new office session of this person; ``page.ask`` asks the server with that same session."""
        page = self.page(width, 844 if width < 500 else 900)
        seen = {}
        page.on("request", lambda r: seen.update(t=r.headers["authorization"]) if "authorization" in r.headers else None)
        page.goto(f"{self.srv.base}/office/?tenant={self.tenant}")
        self.office_sign_in(page, who)
        expect(page.locator("#today-figures")).to_be_visible()

        def ask(method, path, **kw):
            return httpx.request(method, self.srv.base + path, headers={
                "Authorization": seen["t"], "Idempotency-Key": str(uuid.uuid4())}, timeout=20, **kw)
        page.ask = ask
        yield page
        page.context.close()

    def sign_in(self, page, who):
        """At a till or the kitchen screen: whoever was there is signed out, this person enters the PIN."""
        page.goto(f"{self.srv.base}/one/")
        expect(page.locator('.pin-key[aria-label="1"], #lock-button:visible').first).to_be_visible()
        if page.locator("#lock-button").is_visible():
            page.click("#lock-button")
        login(page, who, self.pin[who])
        expect(page.locator("#cashier-name")).to_have_text(who)


def ok(answer):
    assert answer.status_code < 300, answer.text
    return answer.json()


def told(value: int) -> str:
    """3480 -> "34,80 €", as the screens write it."""
    return f"{'−' if value < 0 else ''}{abs(value) // 100},{abs(value) % 100:02d}"


def ask_till(page, method, path, body=None):
    """A question with the session of whoever is signed in at this device."""
    return page.evaluate("""async ([method, path, body]) => {
        const r = await fetch(path, { method, headers: { 'Content-Type': 'application/json', 'Idempotency-Key': crypto.randomUUID(),
            'X-Device-Token': localStorage.getItem('axar.one.device.v1'),
            Authorization: 'Bearer ' + sessionStorage.getItem('axar.one.session.v1') },
            body: body && JSON.stringify(body) });
        return { status: r.status, body: await r.json().catch(() => null) }; }""", [method, path, body])


@contextlib.contextmanager
def first_answer_lost(page, pattern):
    """The server does the work, the answer never arrives. Yields what was sent, so that a retry can be compared."""
    sent = []

    def handle(route):
        if route.request.method != "POST":
            return route.continue_()
        body = json.loads(route.request.post_data or "{}")
        sent.append(route.request.headers.get("idempotency-key") or body.get("request_key"))
        if len(sent) > 1:
            return route.continue_()
        answer = route.fetch()
        assert answer.ok, answer.text()
        return route.abort("connectionreset")
    page.route(pattern, handle)
    yield sent
    page.unroute(pattern, handle)
    assert len(sent) == 2 and sent[0] and sent[0] == sent[1], sent


# ---------------------------------------------------------------- 07:00 the owner sets the company up

def owner_starts_the_company(day):
    page = day.page()
    page.goto(f"{day.srv.base}/")
    for field, value in (("code", CODE), ("company", "Bistroo Kask OÜ"), ("location", "Kesklinn"), ("tills", "Kassa 1"),
                         ("owner", "Mari Kask"), ("login", "mari"), ("password", OWNER_PW), ("password2", OWNER_PW)):
        page.fill(f"#setup-{field}", value)
    page.click("#setup-submit")
    day.secret["Mari"] = page.locator("#setup-totp-secret").inner_text().replace(" ", "")
    day.tenant = page.locator("#setup-open-office").get_attribute("href").split("tenant=")[1]
    page.context.close()


def owner_adds_places_and_people(day, office):
    office.click("#office-tab-places")
    office.click("#place-create summary")
    office.fill(".place-new-name", "Sadam")
    office.click("#place-add")
    sadam = office.locator(".place-box", has_text="Sadam")
    sadam.locator(".register-create summary").click()
    sadam.locator(".register-new-name").fill("Sadama kassa")
    sadam.locator(".register-add").click()
    expect(office.locator(".place-box", has_text="Sadama kassa")).to_be_visible()
    day.place = {{"Kesklinn": "A", "Sadam": "B"}[x["name"]]: x
                 for x in ok(office.ask("GET", "/api/v1/admin/locations"))["locations"]}

    office.click("#office-tab-tables")
    room = office.locator(f'.floor-place[data-location="{day.place["A"]["id"]}"]')
    room.locator(".floor-cell.empty").first.click()
    office.fill(".table-new-name", "Laud 1")
    office.click(".table-add")
    expect(office.locator(".floor-cell.table")).to_contain_text("Laud 1")

    office.click("#office-tab-staff")
    for name, role, where in (("Anu", "manager", "all"), ("Mart", "manager", "A"), ("Kati", "cashier", "A"),
                              ("Toomas", "waiter", "A"), ("Liis", "kitchen", "A"), ("Piret", "cashier", "B")):
        office.click("#staff-create summary")
        office.fill("#staff-new-name", name)
        office.select_option("#staff-new-role", role)
        office.select_option("#staff-new-location", where if where == "all" else str(day.place[where]["id"]))
        office.click("#staff-new-save")
        day.pin[name] = office.locator("#staff-pin-value").inner_text()
        office.click("#staff-pin-hide")
    for name in ("Anu", "Mart"):                        # only managers get an office password
        office.locator("#staff-list li", has_text=name).locator(".staff-office-access").click()
        office.fill("#staff-access-login", name.lower())
        office.fill("#staff-access-password", STAFF_PW)
        office.fill("#staff-access-password2", STAFF_PW)
        office.click("#staff-access-save")
        day.secret[name] = office.locator("#staff-totp-value").inner_text().replace(" ", "")
        office.click("#staff-totp-hide")
    day.staff = {x["display_name"]: x["id"] for x in ok(office.ask("GET", "/api/v1/admin/staff"))}


def owner_gives_mart_his_rights(day, office):
    """Shifts and hours of his own place; the form offers no other place."""
    office.locator("#staff-list li", has_text="Mart").locator(".staff-people-rights").click()
    office.get_by_role("button", name="Koostab ja avaldab").click()
    a = day.place["A"]["id"]
    office.select_option(f"#people-right-{a}-attendance_review", "allow")
    office.select_option(f"#people-right-{a}-attendance_approve", "allow")
    expect(office.locator(f"#people-right-{day.place['B']['id']}-team_view")).to_have_count(0)
    office.fill("#people-right-reason", "Kesklinna juht")
    office.click("#people-right-save")
    expect(office.locator("#staff-people-access")).to_contain_text("Õigused salvestatud")


def owner_registers_devices(day, office):
    office.click("#office-tab-devices")
    for name, till, size in (("Leti tahvel", "Kassa 1", (1024, 768)), ("Köögiekraan", "Kassa 1", (1280, 800)),
                             ("Sadama tahvel", "Sadama kassa", (1024, 768))):
        office.click("#device-create summary")
        office.fill("#device-new-name", name)
        option = office.locator("#device-new-register option", has_text=till)
        office.select_option("#device-new-register", value=option.get_attribute("value"))
        office.click("#device-new-save")
        # The code of the device before stays on the screen until the new one comes: wait for this device's own.
        expect(office.locator("#device-code-once")).to_contain_text(f"Sidumiskood seadmele {name}:")
        page = day.page(*size)
        page.goto(f"{day.srv.base}/one/")
        page.fill("#enroll-code", office.locator("#device-code-value").inner_text())
        page.click("#enroll-submit")
        expect(page.locator("#auth-title")).to_have_text("Sisselogimine")
        day.device[name] = page
        office.click("#office-tab-devices")


def owner_agrees_pay_and_costs(day, office):
    """Through the API: the owner's tab "Töö ja kulud" is being rebuilt and is not what this test is about."""
    key = lambda: str(uuid.uuid4())                                                    # noqa: E731
    for job in ("Kokk", "Teenindaja"):
        ok(office.ask("POST", f"{P}/positions", json={"request_key": key(), "name": job}))
    for who, shift in DAY["A"]["work"].items():
        ok(office.ask("POST", f"{P}/terms", json={
            "request_key": key(), "staff_id": day.staff[who], "effective_at": day.clock.moment("00:00").isoformat(),
            "kind": "hourly", "gross_cents": shift["hour_cents"], "employer_cost_bp": DAY["A"]["employer_cost_bp"]}))
    for category in ("rent", "other"):
        ok(office.ask("POST", f"{P}/day-costs", json={
            "request_key": key(), "location_id": day.place["A"]["id"], "business_date": day.clock.day.isoformat(),
            "category": category, "amount_cents": DAY["A"][category], "status": "confirmed"}))
    return ok(office.ask("POST", f"{P}/portal-invites", json={
        "staff_id": day.staff["Liis"], "email": "liis@example.invalid"}))


def owner_publishes_the_safety_plan(day, office):
    office.click("#office-tab-safe")
    office.select_option("#safe-location", str(day.place["A"]["id"]))
    office.fill("#safe-title", "Külmikute kontroll")
    office.locator("#safe-file").set_input_files({
        "name": "plaan.txt", "mimeType": "text/plain",
        "buffer": "Külmiku temperatuur hommikul\nTeise külmiku temperatuur".encode()})
    office.click("#safe-upload")
    expect(office.locator("#safe-draft")).to_contain_text("vormimustand v1")
    for row in office.locator("#safe-fields .inv-form").all():
        row.get_by_label("Sagedus (kontrolli plaanist)").fill("iga päev")
        row.get_by_label("Piir / tingimus (kontrolli plaanist)").fill("2 kuni 6 kraadi")
    office.click("#safe-save-draft")
    expect(office.locator("#safe-draft")).to_contain_text("vormimustand v2")
    for i in range(2):
        office.select_option(f"#safe-assignee-{i}", day.staff["Liis"])
        office.fill(f"#safe-due-{i}", "11:00")
        office.fill(f"#safe-min-{i}", "2")
        office.fill(f"#safe-max-{i}", "6")
    office.fill("#safe-review-note", "Plaan üle vaadatud")
    office.check("#safe-reviewed")
    office.click("#safe-publish")
    expect(office.locator("#safe-daily")).to_contain_text("Külmikute kontroll")


def invoice(office, no, supplier, place, lines, new=()):
    """One purchase invoice, posted. ``lines``: goods -> (quantity, cents)."""
    office.click('[data-tab="invoices"]')
    office.click('[data-tab="invoices"]')
    office.click("#new-invoice")
    known = office.locator("#inv-supplier option", has_text=supplier)
    office.select_option("#inv-supplier", value=known.get_attribute("value") if known.count() else "new")
    if not known.count():
        office.fill("#inv-new-supplier", supplier)
    office.fill("#inv-no", no)
    stock = office.locator("#inv-warehouse option", has_text=place)
    office.select_option("#inv-warehouse", value=stock.get_attribute("value"))
    for i, (goods, (quantity, cents)) in enumerate(lines.items()):
        if i:
            office.click("#inv-add-line")
        line = office.locator(".inv-line").nth(i)
        if goods in new:
            line.locator(".inv-item").select_option("new")
            line.locator(".inv-new-item").fill(goods)
            line.locator(".inv-new-kind").select_option(new[goods][0])
            line.locator(".inv-new-uom").select_option(new[goods][1])
        else:
            option = line.locator(".inv-item option", has_text=goods)
            line.locator(".inv-item").select_option(value=option.get_attribute("value"))
        line.locator(".inv-qty").fill(str(quantity))
        line.locator(".inv-net").fill(told(cents))
    office.click("#inv-save")
    office.locator(f"tr[data-doc='{no}'] .inv-post").click()
    expect(office.locator(f"tr[data-doc='{no}']")).to_contain_text("Kinnitatud")


def owner_makes_the_menu(day, office):
    """Two products, their goods and what one portion takes. Sadam pays another price for the same lemonade."""
    _new_product(office, "SUPP", SOUP, told(DAY["prices"][SOUP]), "kitchen")
    _new_product(office, "LIMO", LEMONADE, told(DAY["prices"][LEMONADE]), "bar")
    invoice(office, "S-1", "Joogid OÜ", "Sadam", DAY["B"]["bought"], {"Limonaadipudel": ("resale", "pcs")})
    ok(office.ask("POST", "/api/v1/inventory/items", json={"sku": "SUPIPOHI", "name": "Supipõhi", "uom": "l", "kind": "ingredient"}))
    office.reload()                                     # the office reads the list of goods when it opens,
    day.office_sign_in(office, "Mari")                  # and a reloaded office asks who is there
    office.click('[data-tab="invoices"]')
    _recipe(office, SOUP, "Supipõhi (l)", "0,25")
    office.locator(f'.inv-offer[data-offer="{LEMONADE}"]').click()
    office.select_option("#link-item", label="Limonaadipudel")
    office.click("#link-save")
    expect(office.locator(f'.inv-offer[data-offer="{LEMONADE}"]')).to_contain_text("laokaup")


def anu_approves_the_prices(day):
    """Four eyes: the owner cannot approve her own price, and Mart's place does not decide the whole company's."""
    with day.office("Anu") as office:
        office.click("#office-tab-catalog")
        waiting = office.locator("#cat-pending li[data-version]")
        for left in (1, 0):
            waiting.first.locator(".cat-approve").click()
            expect(waiting).to_have_count(left)


# ---------------------------------------------------------------- 08:00 the manager of place A

def mart_plans_the_shifts(day, office):
    office.click("#office-tab-team-board")
    for who, job in (("Liis", "Kokk"), ("Toomas", "Teenindaja")):
        shift, hand = DAY["A"]["work"][who], Hand(office)
        hand.press("#team-plan-new")
        hand.choose("#team-plan-staff", label=who)
        hand.choose("#team-plan-job", label=job)
        hand.fill("#team-plan-start", f"{day.clock.day}T{shift['from']}")
        hand.fill("#team-plan-end", f"{day.clock.day}T{shift['to']}")
        hand.choose("#team-plan-status", value="approved")
        expect(office.locator("#team-plan-place option")).to_have_text(["Kesklinn"])
        hand.press("#team-plan-save")
        expect(office.locator("#team-results .card", has_text=who)).to_contain_text("Avaldatud")
        day.effort["publish_one_shift"] = hand


def mart_receives_the_delivery(day, office):
    invoice(office, "K-1", "Talu OÜ", "Kesklinn", DAY["A"]["bought"])


def mart_sees_and_changes_nothing_of_sadam(day, office):
    """The screens do not show the other place, and the server refuses it when asked directly."""
    b, today = day.place["B"], day.clock.day.isoformat()
    for tab in ("staff", "people-costs", "devices", "settings"):
        expect(office.locator(f"#office-tab-{tab}")).to_have_count(0)
    office.click("#office-tab-today")
    for tab in ("today", "sales", "shifts", "team-board", "places"):
        office.click(f"#office-tab-{tab}")
        expect(office.locator("#office-body")).not_to_contain_text("Laadin")
        expect(office.locator("#office-body")).not_to_contain_text("Sadam")
        expect(office.locator("#office-body")).not_to_contain_text("Piret")
    stock = ok(office.ask("GET", "/api/v1/inventory/stock"))
    own = {w["id"] for w in day.place["A"]["warehouses"]}
    # F119, the owner's decision: he may know how many bottles Sadam has, never what they cost
    assert {x["warehouse_id"] for x in stock if x["value_cents"] is not None} == own, stock
    b_stock = b["warehouses"][0]["id"]
    lemonade = next(x["item_id"] for x in stock if x["name"] == "Limonaadipudel")
    supplier = ok(office.ask("GET", "/api/v1/inventory/suppliers"))[0]["id"]
    refused = [
        ("GET", f"/api/v1/admin/sales-report?location_id={b['id']}", None),
        ("GET", f"/api/v1/admin/day-closures/preview?location_id={b['id']}", None),
        ("GET", f"{P}/day-result", None), ("GET", f"{P}/terms", None), ("GET", "/api/v1/admin/staff", None),
        ("POST", "/api/v1/admin/day-closures", {"location_id": b["id"], "business_date": today}),
        ("PUT", f"/api/v1/admin/locations/{b['id']}", {"name": "Mardi oma"}),
        ("POST", "/api/v1/inventory/counts", {"warehouse_id": b_stock}),
        ("POST", "/api/v1/inventory/write-offs", {
            "warehouse_id": b_stock, "reason": "damaged", "lines": [{"item_id": lemonade, "qty_micro": 1_000_000}]}),
        ("POST", "/api/v1/inventory/documents", {
            "supplier_id": supplier, "doc_type": "invoice", "doc_no": "VALE-1", "doc_date": today, "warehouse_id": b_stock,
            "lines": [{"item_id": lemonade, "qty_micro": 1_000_000, "net_cents": 100, "vat_rate_bp": 2400}]}),
        ("POST", f"{P}/team-plan", {
            "request_key": str(uuid.uuid4()), "staff_id": day.staff["Piret"], "location_id": b["id"], "position": "Kokk",
            "position_id": ok(office.ask("GET", f"{P}/team-board"))["jobs"][0]["id"], "kind": "plan", "status": "draft",
            "starts_at": day.clock.moment("20:00").isoformat(), "ends_at": day.clock.moment("21:00").isoformat()}),
    ]
    answers = {}
    for method, path, body in refused:
        r = office.ask(method, path, **({"json": body} if body else {}))
        if r.status_code not in (403, 404):
            answers[f"{method} {path}"] = (r.status_code, r.text)
    assert answers == {}, answers


# ---------------------------------------------------------------- 09:00 the staff come to work

def clock(day, page, who, hhmm, kind, lose=False):
    """One of the four clock buttons, at exactly this time. Pressed twice; ``lose``: the answer also gets lost."""
    after = {"start": "end", "break_start": "break_end", "break_end": "break_start", "end": "start"}[kind]
    with day.clock.exactly(hhmm):
        day.sign_in(page, who)
        if who == "Liis":                               # the menu is hers once the sales view is gone from it
            expect(page.locator('[data-mode="express"]')).to_be_hidden()
        hand = Hand(page)
        hand.press('[data-mode="manager"]')
        button = page.locator(f"#clock-{kind}")
        expect(button).to_be_visible()
        if lose:
            with first_answer_lost(page, "**/api/v1/people/punches"):
                hand.twice(button)
                page.click("#clock-refresh")            # "Vastus jäi saamata"
                page.click("#clock-retry")
                expect(page.locator(f"#clock-{after}")).to_be_visible()
        else:
            hand.twice(button)
        expect(page.locator(f"#clock-{after}")).to_be_visible()
    if kind == "start":
        hand.presses += len(day.pin[who]) + 1           # the PIN and "Logi sisse"
        day.effort["clock_in"] = hand


def liis_measures_the_fridges(day, invite):
    """On her own phone. One fridge is fine; the other is too warm: she acts, then measures again."""
    phone = day.page(390, 844)
    phone.goto(f"{day.srv.base}/people/#" + str(httpx.QueryParams(
        {"tenant": invite["tenant_id"], "email": invite["email"], "code": invite["code"]})))
    phone.fill("#password", STAFF_PW)
    phone.click("#activate")
    day.secret["Liis"] = phone.locator("code").inner_text()
    phone.click("#setup-done")
    hand = Hand(phone)                                  # every later visit starts like this too
    hand.fill("#password", STAFF_PW)
    hand.fill("#totp", day.code("Liis"))
    hand.press("#login")
    day.effort["safe_sign_in_on_the_phone"] = hand
    expect(phone.get_by_text("Tere, Liis!")).to_be_visible()

    hand = Hand(phone)
    hand.press("#view-safe")
    value, save = phone.locator('[id^="safe-actual-"]'), phone.locator('[id^="safe-save-"]')
    expect(value).to_have_count(2)
    hand.fill(value.first, "4,0")
    hand.twice(save.first)
    expect(phone.get_by_text("Piirides", exact=True)).to_be_visible()
    day.effort["safe_measurement"] = hand

    value.fill("8,0")
    with first_answer_lost(phone, "**/api/v1/people/safe/observations"):
        save.click()
        expect(phone.locator("[role=alert]")).to_be_visible()
        expect(value).to_have_value("8,0")              # nothing has to be typed again
        save.click()
        expect(phone.get_by_text("Kõrvalekalle · lahendamata")).to_be_visible()
    phone.locator('[id^="safe-deviation-value-"]').select_option("isolated")
    phone.locator('[id^="safe-deviation-note-"]').fill("Toit viidud teise külmikusse")
    phone.locator('[id^="safe-deviation-save-"]').click()
    expect(phone.get_by_text("Vajab järelmõõtmist")).to_be_visible()
    phone.locator('[id^="safe-deviation-value-"]').fill("4,0")
    phone.locator('[id^="safe-deviation-save-"]').click()
    expect(phone.get_by_text("Ootab sõltumatut ülevaatust")).to_be_visible()
    phone.context.close()


# ---------------------------------------------------------------- 11:00 service

def kati_opens_the_drawer(day):
    till = day.device["Leti tahvel"]
    day.sign_in(till, "Kati")
    open_drawer(till, told(DAY["A"]["float"]))


def toomas_sells_at_the_counter(day):
    till = day.device["Leti tahvel"]
    day.sign_in(till, "Toomas")
    expect(till.locator("#open-drawer")).to_have_count(0)            # a waiter sells, the drawer is Kati's
    # 1: the guest takes one lemonade fewer; "Kinnita makse" is pressed twice
    add(till, SOUP, 2)
    add(till, LEMONADE, 2)
    wait_quote(till)
    till.locator(f'#basket-items button[aria-label="Vähenda: {LEMONADE}"]').click()
    expect(till.locator("#total")).to_have_text("14,90 €")
    wait_quote(till)
    till.click("#pay-button")
    till.fill("#tender-input", "20,00")
    till.locator("#confirm-payment").dblclick()
    expect(till.locator("#change-due")).to_have_text("Tagasi 5,10 €")
    till.click("#next-customer")
    # 2: exact cash; the answer to the payment is lost and the same payment is tried again
    hand = Hand(till)
    hand.press(f'#product-grid button[aria-label^="Lisa ostukorvi: {LEMONADE},"]')
    wait_quote(till)
    hand.press("#pay-button")
    with first_answer_lost(till, "**/api/v1/sales/cash"):
        hand.press("#confirm-payment")
        retry = till.get_by_role("button", name="Proovi uuesti (sama makse)")
        retry.click()
        expect(till.locator("#change-due")).to_be_visible()
    hand.press("#next-customer")
    day.effort["counter_sale"] = hand


@contextlib.contextmanager
def no_live_news(page):
    """The till hears of its own order over the live stream before anybody can press again; here it does not."""
    page.route("**/api/v1/events/stream*", lambda route: route.abort())
    page.reload()
    expect(page.locator("#lock-button")).to_be_visible()
    page.evaluate("() => Object.defineProperty(document, 'hidden', { get: () => true, configurable: true })")
    yield
    page.unroute("**/api/v1/events/stream*")
    page.reload()


def toomas_serves_the_table(day):
    till, kitchen = day.device["Leti tahvel"], day.device["Köögiekraan"]
    day.sign_in(kitchen, "Liis")                       # a cook starts on the kitchen screen
    expect(kitchen.locator('.ticket[data-ticket="1"]')).to_contain_text(f"2 × {SOUP}")
    with no_live_news(till):
        hand = Hand(till)
        hand.press('[data-mode="tables"]')
        hand.press(till.locator("#table-grid .table-card", has_text="Laud 1"))
        expect(till.locator("#basket-title")).to_contain_text("Laud 1")
        hand.press(f'#product-grid button[aria-label^="Lisa ostukorvi: {SOUP},"]', 2)
        hand.press(f'#product-grid button[aria-label^="Lisa ostukorvi: {LEMONADE},"]', 2)
        expect(till.locator("#basket-count")).to_have_text("4")
        wait_quote(till)
        with first_answer_lost(till, "**/api/v1/orders/*/kitchen"):
            hand.press("#send-button")
            expect(till.locator("#order-message")).to_contain_text("topeltpiletit ei teki")
            till.click("#send-button")
            expect(till.locator("#order-message")).to_contain_text("saadetud")
        day.effort["table_order"] = hand
    # the guests want one soup more; the table is still there after the reload, the send is pressed twice
    till.click('[data-mode="tables"]')
    till.locator("#table-grid .table-card", has_text="Laud 1").click()
    expect(till.locator("#basket-count")).to_have_text("4")
    till.locator(f'#basket-items button[aria-label="Lisa: {SOUP}"]').click()
    expect(till.locator("#basket-count")).to_have_text("5")
    wait_quote(till)
    till.locator("#send-button").dblclick()
    expect(till.locator("#order-message")).to_contain_text("saadetud")


def liis_cooks_and_toomas_takes_the_card(day):
    till, kitchen = day.device["Leti tahvel"], day.device["Köögiekraan"]
    orders = kitchen.locator(".ticket", has_text="Laud 1")
    expect(orders).to_have_count(2)
    tickets = ask_till(kitchen, "GET", "/api/v1/kitchen/tickets")["body"]
    pieces = [(t["table_name"], ln["name"], ln["quantity"]) for t in tickets for ln in t["lines"]]
    counter = "Leti tellimus · Kassa 1"
    assert sorted(pieces) == sorted(
        [(counter, SOUP, 2), (counter, LEMONADE, 1), (counter, LEMONADE, 1),
         ("Laud 1", SOUP, 2), ("Laud 1", LEMONADE, 2), ("Laud 1", SOUP, 1)]), tickets
    for ticket in sorted(t["ticket_no"] for t in tickets):
        kitchen.locator(f'.ticket[data-ticket="{ticket}"] .ticket-ready').click()
        expect(kitchen.locator(f'.ticket[data-ticket="{ticket}"]')).to_have_attribute("data-status", "ready")
    till.click('[data-mode="tables"]')
    table = till.locator("#table-grid .table-card", has_text="Laud 1")
    expect(table).to_contain_text("Valmis – vii lauda", timeout=10_000)
    table.click()
    wait_quote(till)
    till.click("#card-button")
    expect(till.locator("#bill-confirm")).to_have_text("Saada terminali 23,60 €")      # the terminal is simulated
    till.locator("#bill-confirm").dblclick()
    expect(till.locator("#next-customer")).to_be_visible()
    till.click("#next-customer")


def kati_refunds_with_marts_pin(day):
    till = day.device["Leti tahvel"]
    sale, product, _pieces, goods = DAY["A"]["refund"]
    day.sign_in(till, "Kati")
    till.click('[data-mode="manager"]')
    refunds = till.locator("#sales-list button", has_text="Tagasta")
    expect(refunds).to_have_count(3)
    refunds.nth(2 - sale).click()                       # the newest sale stands first
    till.locator(f'button[aria-label="Tagasta veel: {product}"]').click()
    till.fill("#refund-reason", "supp oli külm")
    till.locator(".refund-disposition").select_option(goods)
    till.fill("#approver-pin", day.pin["Toomas"])       # a waiter is not a manager
    till.click("#confirm-refund")
    expect(till.locator(".state-box.error, .pay-state.error").first).to_contain_text("juhataja kinnitus ebaõnnestus")
    till.fill("#approver-pin", day.pin["Mart"])
    till.locator("#confirm-refund").dblclick()
    expect(till.locator("#refund-paid")).to_have_text(f"Välja {told(DAY['prices'][product])} €")


def cook_and_waiter_reach_no_pay_and_no_prices(day):
    a, kitchen, till = day.place["A"], day.device["Köögiekraan"], day.device["Leti tahvel"]
    for page, who in ((kitchen, "Liis"), (till, "Toomas")):
        day.sign_in(page, who)
        answers = {path: ask_till(page, method, path, body)["status"] for method, path, body in (
            ("GET", f"{P}/terms", None), ("GET", f"{P}/day-result", None), ("GET", f"{P}/team-board", None),
            ("GET", "/api/v1/admin/sales-report", None), ("GET", "/api/v1/catalog/products", None),
            ("GET", "/api/v1/pricing/prices/pending", None), ("GET", "/api/v1/inventory/stock", None),
            ("POST", "/api/v1/pricing/prices", {"product_id": 1, "price_cents": 1}),
            ("POST", f"{P}/day-costs", {"request_key": str(uuid.uuid4()), "location_id": a["id"], "category": "rent",
                                        "business_date": day.clock.day.isoformat(), "amount_cents": 0, "status": "confirmed"}))}
        assert set(answers.values()) <= {401, 403}, (who, answers)
        page.goto(f"{day.srv.base}/office/")            # the till's sign-in opens nothing here
        expect(page.locator("#login-submit")).to_be_visible()
        expect(page.locator("#office-menu")).to_be_hidden()


def piret_sells_at_sadam(day):
    till = day.device["Sadama tahvel"]
    day.sign_in(till, "Piret")
    open_drawer(till, told(DAY["B"]["float"]))
    add(till, LEMONADE, 4)
    wait_quote(till)
    till.click("#pay-button")
    till.click("#confirm-payment")
    expect(till.locator("#change-due")).to_be_visible()
    till.click("#next-customer")


# ---------------------------------------------------------------- 15:00 the shelf, 17:00 the evening

def mart_counts_the_lemonade(day, office, want):
    office.click('[data-tab="invoices"]')
    office.click('[data-tab="counts"]')
    expect(office.locator("#cnt-wh option")).to_have_count(1)       # his own stock only
    office.fill("#cnt-note", "Limonaad üle loetud")
    office.click("#cnt-new")
    row = office.locator(".inv-count-lines tbody tr", has_text="Limonaadipudel")
    row.locator(".cnt-qty").fill(str(want["stock_qty"]["Limonaadipudel"]))
    row.locator(".cnt-qty").press("Tab")                            # every line is kept as it is counted
    expect(office.locator("#cnt-saved")).to_have_text("Kõik loetu on salvestatud.")
    _post_count(office)
    expect(office.locator("#inv-body .section-label")).to_contain_text("Kinnitatud")
    expect(office.locator("#inv-body .cnt-summary")).to_contain_text(f"puudujääk {told(want['loss'])}")


def close_drawer(day, till_name, who, cents):
    till = day.device[till_name]
    day.sign_in(till, who)
    drawer_action(till, "menu-close-drawer")
    till.fill("#counted-input", told(cents))
    till.click("#close-next")
    till.click("#confirm-close")
    expect(till.locator("#modal-content")).to_contain_text("Kassa suletud")


def mart_approves_the_hours(day):
    """On his phone. He says which pause is paid; the clock does not know."""
    with day.office("Mart", width=390) as office:
        hand = Hand(office)
        hand.press("#office-tab-team-board")
        hand.press("#team-clock-load")
        box = office.locator("#team-clock-review")
        for who, shift in DAY["A"]["work"].items():
            card = box.locator("section", has_text=who)
            hand.choose(card.locator('[id^="team-clock-pause-"]'), value="paid" if shift["pause"][2] else "unpaid")
            hand.press(card.get_by_role("button", name="Loo tööaja mustand"))
            expect(card).to_contain_text("Kinnitamise ootel")
            hand.press(card.get_by_role("button", name="Kinnita täpselt see tööaeg"))
            expect(card).to_contain_text("Kinnitatud")
        day.effort["approve_hours_of_two"] = hand


def close_the_day(office, place):
    office.click("#office-tab-today")
    office.click("#office-tab-shifts")
    office.click(f"#z-close-{place['id']}")
    office.click(f"#z-confirm-{place['id']}")
    expect(office.locator("#closing-report")).to_contain_text("Z-aruanne nr 1")


def mari_confirms_the_deviation(day, office):
    office.click("#office-tab-safe")
    office.locator('[id^="safe-dev-note-"]').fill("Üle vaadatud")
    office.locator('[id^="safe-dev-verify-"]').click()
    expect(office.locator("#safe-deviation-queue")).to_contain_text("Lahendamata kõrvalekaldeid ei ole")


# ---------------------------------------------------------------- the same numbers everywhere

def what_the_product_says(day, office):
    """Every number of the oracle, from the server. Where two registers have the same number, both must say it."""
    seen = {}
    results = {r["location_id"]: r for r in ok(office.ask("GET", f"{P}/day-result"))["places"]}
    drawers = ok(office.ask("GET", "/api/v1/admin/drawers"))["drawers"]
    stock = ok(office.ask("GET", "/api/v1/inventory/stock"))
    today = {x["location_id"]: x for x in ok(office.ask("GET", "/api/v1/admin/today"))["places"]}
    for key, place in day.place.items():
        sold = ok(office.ask("GET", f"/api/v1/admin/sales-report?location_id={place['id']}"))["totals"]
        z = ok(office.ask("GET", f"/api/v1/admin/day-closures/preview?location_id={place['id']}"))
        frozen, result = z["closure"]["report"], results[place["id"]]
        shift, = [d for d in drawers if d["location"]["id"] == place["id"]]
        shelf = [x for x in stock if x["warehouse_id"] in {w["id"] for w in place["warehouses"]} and x["qty_micro"]]
        assert today[place["id"]]["net_cents"] == sold["net_cents"] == frozen["net_cents"], (today, sold, frozen)
        assert result["net_revenue_cents"] == sold["net_cents"] - sold["net_vat_cents"], (result, sold)
        assert shift["expected_cents"] == shift["counted_cents"] and shift["variance_cents"] == 0, shift
        seen[key] = {
            "sale_count": sold["sale_count"], "gross": sold["sales_cents"], "refund": sold["refunds_cents"],
            "net": sold["net_cents"], "vat": sold["net_vat_cents"], "net_without_vat": result["net_revenue_cents"],
            "card": sold["net_cents"] - (shift["cash_sales_cents"] - shift["cash_refunds_cents"]),
            "drawer": shift["counted_cents"], "stock_qty": {x["name"]: oracle.Fraction(x["qty_micro"], 10**6) for x in shelf},
            "stock_value": sum(x["value_cents"] for x in shelf), "cogs": result["cogs_cents"],
            "loss": result["stock_loss_cents"], "paid_seconds": result["paid_seconds"], "labour": result["labour_cents"],
            "result": result["operating_result_cents"],
        }
    return seen


def the_screens_say_the_same(day, office, want, own_place_only):
    """What a person reads: Täna, Müük and the day's Z. Mart reads place A, Mari the company."""
    a, b = want["A"], want["B"]
    net, vat = (a[k] if own_place_only else a[k] + b[k] for k in ("net", "vat"))
    office.click("#office-tab-today")
    office.click("#office-tab-today")
    expect(office.locator('#today-figures [data-fig="net"] dd')).to_have_text(f"{told(net)} €")
    if not own_place_only:
        for key in ("A", "B"):
            expect(office.locator(f'#today-places tr[data-place="{day.place[key]["id"]}"] td').first).to_have_text(
                f"{told(want[key]['net'])} €")
    office.click("#office-tab-sales")
    expect(office.locator('#sales-totals [data-fig="net"] dd')).to_have_text(f"{told(net)} €")
    expect(office.locator('#sales-totals [data-fig="vat"] dd')).to_have_text(f"{told(vat)} €")
    office.click("#office-tab-shifts")
    shift = office.locator("#shift-list li", has_text="Kesklinn")
    expect(shift.locator('[data-fig="counted"] dd')).to_have_text(re.compile(re.escape(f"{told(a['drawer'])} €")))
    office.click('[data-tab="invoices"]')
    office.click('[data-tab="stock"]')
    stock = a["stock_value"] if own_place_only else a["stock_value"] + b["stock_value"]
    expect(office.locator("#inv-body .inv-total")).to_contain_text(f"{told(stock)} €")


def one_effect_each(day, office):
    """Pressed twice, answers lost, tried again: still one of everything."""
    b = day.clock.day.isoformat()
    punches = ok(office.ask("GET", f"{P}/punches?day={b}"))
    assert [p["kind"] for p in punches if p["staff_id"] == day.staff["Toomas"]] == ["start", "break_start", "break_end", "end"]
    assert [p["kind"] for p in punches if p["staff_id"] == day.staff["Liis"]] == ["start", "break_start", "break_end", "end"]
    assert {p["state"] for p in punches} == {"accepted"}, punches
    plan, = ok(office.ask("GET", "/api/v1/admin/safe/daily"))["plans"]
    assert [(f["state"], f["observation"]["value"]) for f in plan["fields"]] == [("pass", 40), ("deviation", 80)], plan
    assert plan["fields"][1]["deviation"]["state"] == "reviewed_closed", plan


def the_registers_agree(office):
    for _ in range(50):                                 # the worker catches up with the last events
        checks = {c["check"]: c for c in ok(office.ask("GET", "/api/v1/admin/reconciliation"))["checks"]}
        if checks["R7.event_pipeline"]["status"] == "ok":
            break
        time.sleep(0.2)
    # Nothing receives the accounting export yet (docs/discovery/shared-day.md, "not proved"): it must say so.
    assert {k: c for k, c in checks.items() if c["status"] != "ok"}.keys() == {"R8.books_export"}, checks


# ---------------------------------------------------------------- the day

@pytest.fixture
def database():
    """Where the day is kept: SQLite as on a till, or with ``AXAR_TEST_PG`` a new PostgreSQL database that the server
    reaches as ``axar_app``, the role that row level security binds, as in the cloud."""
    base = os.environ.get("AXAR_TEST_PG")
    if not base:
        yield {}
        return
    name, password = f"axar_day_{uuid.uuid4().hex[:12]}", "axar_app_test_only"      # the password tests/conftest.py uses
    admin = create_engine(f"{base}/postgres", isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text("SELECT pg_advisory_lock(8115)"))                      # the role is shared with the server suite
        if c.scalar(text("SELECT 1 FROM pg_roles WHERE rolname = 'axar_app'")) is None:
            c.execute(text(f"CREATE ROLE axar_app LOGIN PASSWORD '{password}'"))
        c.execute(text("SELECT pg_advisory_unlock(8115)"))
        c.execute(text(f'CREATE DATABASE "{name}"'))
    app = make_url(f"{base}/{name}").set(username="axar_app", password=password).render_as_string(hide_password=False)
    try:
        yield {"AXAR_POS_DATABASE_URL": app, "AXAR_POS_ADMIN_DATABASE_URL": f"{base}/{name}"}
        with create_engine(f"{base}/{name}").connect() as c:                  # the day was really kept here, not in a file
            assert c.scalar(text("SELECT count(*) FROM sales")) > 0
    finally:
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def test_a_shared_day_from_an_empty_install_to_the_owners_result(browser, tmp_path, database):
    _not_across_midnight(300)
    want = oracle.expected()
    clock_file = tmp_path / "clock"
    hours = Clock(clock_file)
    hours.at("07:00")
    srv = DayServer(tmp_path, {"AXAR_POS_DEMO_IDENTITY": None, "AXAR_POS_SEED_DEMO": None, "AXAR_POS_SECRET_KEY": KEY,
                               "AXAR_POS_SETUP_CODE": CODE, "AXAR_POS_INPROCESS_WORKER": "1",
                               "SHARED_DAY_CLOCK": str(clock_file), **database})
    day = Day(browser, srv, hours)
    try:
        owner_starts_the_company(day)
        with day.office("Mari") as office:
            owner_adds_places_and_people(day, office)
            owner_gives_mart_his_rights(day, office)
            owner_registers_devices(day, office)
            invite = owner_agrees_pay_and_costs(day, office)
            owner_publishes_the_safety_plan(day, office)
            owner_makes_the_menu(day, office)
        anu_approves_the_prices(day)

        hours.at("08:00")
        with day.office("Mart") as office:
            mart_plans_the_shifts(day, office)
            mart_receives_the_delivery(day, office)

        kitchen, till = day.device["Köögiekraan"], day.device["Leti tahvel"]
        clock(day, kitchen, "Liis", "09:00", "start")
        liis_measures_the_fridges(day, invite)
        clock(day, till, "Toomas", "10:00", "start", lose=True)

        hours.at("11:00")
        kati_opens_the_drawer(day)
        toomas_sells_at_the_counter(day)
        toomas_serves_the_table(day)
        liis_cooks_and_toomas_takes_the_card(day)
        piret_sells_at_sadam(day)

        clock(day, kitchen, "Liis", "12:00", "break_start")
        clock(day, kitchen, "Liis", "12:30", "break_end")
        clock(day, till, "Toomas", "13:00", "break_start")
        clock(day, till, "Toomas", "13:15", "break_end")

        hours.at("14:00")
        kati_refunds_with_marts_pin(day)
        cook_and_waiter_reach_no_pay_and_no_prices(day)

        hours.at("15:00")
        with day.office("Mart") as office:
            mart_counts_the_lemonade(day, office, want["A"])
            mart_sees_and_changes_nothing_of_sadam(day, office)

        clock(day, till, "Toomas", "16:00", "end")
        clock(day, kitchen, "Liis", "17:00", "end")
        close_drawer(day, "Leti tahvel", "Kati", want["A"]["drawer"])
        close_drawer(day, "Sadama tahvel", "Piret", want["B"]["drawer"])
        mart_approves_the_hours(day)

        hours.at("18:00")
        with day.office("Mart") as office:
            close_the_day(office, day.place["A"])
            the_screens_say_the_same(day, office, want, own_place_only=True)
        with day.office("Mari") as office:
            mari_confirms_the_deviation(day, office)
            close_the_day(office, day.place["B"])
            the_screens_say_the_same(day, office, want, own_place_only=False)
            the_registers_agree(office)
            seen = what_the_product_says(day, office)
            assert oracle.differences(want, seen) == []
            one_effect_each(day, office)

        hours.at("20:00")
        srv.stop()                                      # a restart: the same database, new sessions
        srv.start()
        with day.office("Mari") as office:
            assert oracle.differences(want, what_the_product_says(day, office)) == []
            one_effect_each(day, office)
            the_screens_say_the_same(day, office, want, own_place_only=False)
            hours.at("20:05")
            office.reload()                             # a reload signs out; the numbers stay
            day.office_sign_in(office, "Mari")
            the_screens_say_the_same(day, office, want, own_place_only=False)

        # the numbers of this day would not pass for a day with one mistake in it
        for mistake, where, wrong in oracle.wrong_days():
            assert any(d.startswith(f"A.{where}:") for d in oracle.differences(oracle.expected(wrong), seen)), mistake
        assert day.errors == [], day.errors
        report = {k: {"presses": h.presses, "fields": h.fields} for k, h in day.effort.items()}
        print(json.dumps({"effort": report}, ensure_ascii=False, indent=1))
        if os.environ.get("AXAR_UX_REPORT"):
            Path(os.environ["AXAR_UX_REPORT"]).write_text(json.dumps(report, indent=1), encoding="utf-8")
    finally:
        srv.stop()


def test_the_oracle_is_the_sum_on_paper():
    """The numbers in the oracle's heading, typed in by hand, so that a slip in its code cannot hide."""
    a, b = oracle.expected()["A"], oracle.expected()["B"]
    assert (a["gross"], a["refund"], a["net"], a["vat"], a["net_without_vat"]) == (4100, 620, 3480, 673, 2807)
    assert (a["drawer"], a["cogs"], a["loss"], a["stock_value"]) == (6120, 820, 80, 5020)
    assert a["stock_value"] + a["cogs"] + a["loss"] == 4000 + 1920
    assert (a["paid_seconds"], a["labour"], a["result"]) == (13 * 3600 + 1800, 10035 + 6422, -18150)
    assert (b["net"], b["vat"], b["drawer"], b["stock_value"], b["labour"], b["result"]) == (1000, 194, 3000, 600, None, None)


@pytest.mark.parametrize("mistake,where,wrong", list(oracle.wrong_days()), ids=lambda x: x if isinstance(x, str) else "")
def test_the_oracle_tells_a_wrong_day_from_the_real_one(mistake, where, wrong):
    found = oracle.differences(oracle.expected(wrong), oracle.expected())
    assert any(d.startswith(f"A.{where}:") for d in found), mistake
