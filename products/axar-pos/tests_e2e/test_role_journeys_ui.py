"""One working day by role with real sign-in (#415): how many presses each person needs, and what they must not see."""

from __future__ import annotations

import os
import re
import time
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from playwright.sync_api import expect

from axar_pos import auth
from test_server_auth import OWNER_PW, auth_server, login  # noqa: F401  (auth_server: a fixture)

P = "/api/v1/inventory/catering"
CHIEF_PW = "salasona-1234-abcd"                                # synthetic, for this test server only


def ok(r):
    assert r.status_code in (200, 201), r.text
    return r.json()


@pytest.fixture
def confirmed(auth_server):  # noqa: F811
    """The owner writes one event for today at this place and one at another place; both clients say yes."""
    with httpx.Client(base_url=auth_server.base, headers=auth_server.owner_headers) as c:
        here = ok(c.get("/api/v1/admin/locations"))["locations"][0]["id"]
        far = ok(c.post("/api/v1/admin/locations", json={"code": "KAUGE", "name": "Aia kohvik"}))["id"]
        today = ok(c.get("/api/v1/admin/today"))["business_date"]
        product = next(x["id"] for x in ok(c.get("/api/v1/catalog/products")) if x["name"] == "Päevasupp")
        houses = {w["location_id"]: w["id"] for w in ok(c.get("/api/v1/inventory/warehouses"))}
        if here not in houses:
            houses[here] = ok(c.post("/api/v1/inventory/warehouses", json={"location_id": here, "code": "KOOK", "name": "Köögi ladu", "is_default": True}))["id"]
        for n, (place, title) in enumerate(((here, "Kase pidu"), (far, "Võõras pidu")), 1):
            what = {"warehouse_id": houses[place], "event_date": today, "guests": 80, "costs": {}, "lines": [{"product_id": product, "count": 1, "section": "main"}]}
            seal = ok(c.post(P + "/preview", json=what))["estimate_hash"]
            d = ok(c.post(P + "/drafts", json={"request_key": f"journey-draft-{n}", "title": title, "expected_revision": 0, "preview": what, "estimate_hash": seal}))
            o = ok(c.post(P + "/offers", json={"request_key": f"journey-offer-{n}", "expected_revision": 0, "fees": [], "advance_bp": 0,
                "options": [{"draft_id": d["draft_id"], "revision": d["revision"]}], "client": {"name": "Salajane OÜ", "contact": "Mari Salajane"},
                "seller": {"name": "Demo OÜ"}, "valid_until": today}))
            ok(c.post(P + f"/offers/{o['offer_id']}/marks", json={"revision": 1, "request_key": f"journey-yes-{n}", "kind": "accepted",
                "on_date": today, "draft_id": d["draft_id"], "person": "Mari Salajane"}))
        cook = ok(c.post("/api/v1/admin/staff", json={"display_name": "Kokk", "pin": "6284", "roles": [{"role": "kitchen", "location_id": here}]}))["id"]
        chief = ok(c.post("/api/v1/admin/staff", json={"display_name": "Koht", "roles": [{"role": "manager", "location_id": here}]}))["id"]
        auth_server.chief = ok(c.put(f"/api/v1/admin/staff/{chief}/credentials", json={"login": "koht", "password": CHIEF_PW}))["totp_secret"]
        regs = [x["id"] for x in ok(c.get("/api/v1/admin/registers"))]
        ok(c.put(f"/api/v1/admin/staff/{cook}/registers", json={"register_ids": regs}))
    return auth_server


def test_the_cook_signs_in_and_sees_todays_event_without_a_press(browser, confirmed):
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True)
    p = ctx.new_page()
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.goto(f"{confirmed.base}/one/")
    p.fill("#enroll-code", confirmed.enroll_code())
    p.click("#enroll-submit")
    login(p, "Kokk", "6284")
    near = p.locator("#kds-events .kds-event")
    expect(near).to_have_count(1)                              # the other place's event is not the cook's
    expect(near).to_contain_text("Täna")
    expect(near).to_contain_text("Kase pidu · 80 külalist")
    near.click()                                               # first press: what is made
    soup = p.locator("[data-event='Kase pidu'] .dish-order")
    expect(soup).to_contain_text("Päevasupp")
    soup.click()                                               # second press: how it is made, for this many
    expect(p.locator("#dish-times")).to_have_text("80 portsjonit")
    for word in ("Salajane", "Võõras"):
        expect(p.locator("body")).not_to_contain_text(word)
    assert "€" not in p.locator("body").inner_text()           # what stands on the screen: no price, no cost
    p.click("#close-modal")

    p.click("#lock-top")                                       # the next person on the same phone sees nothing of it
    expect(p.locator("#auth-title")).to_have_text("Sisselogimine")
    p.route("**/api/v1/kitchen/events", lambda route: route.abort())
    login(p, "Mart", "7351")
    p.click('[data-mode="kitchen"]')
    expect(p.locator("#kds-events")).to_contain_text("Üritusi ei saanud laadida")
    expect(p.locator("body")).not_to_contain_text("Kase pidu")
    assert errors == [], errors
    ctx.close()


@pytest.mark.parametrize("width", [1366, 390])
def test_the_place_manager_opens_todays_event_in_one_press_and_knows_the_client_has_said_yes(browser, confirmed, width):
    b = confirmed.base
    ctx = browser.new_context(viewport={"width": width, "height": 800})
    p = ctx.new_page()
    wrong = []
    p.on("pageerror", lambda e: wrong.append(str(e)))
    p.on("response", lambda r: wrong.append((r.status, r.url)) if r.status >= 400 else None)
    p.goto(f"{b}/office/")
    for f, v in (("tenant", "demo"), ("user", "koht"), ("password", CHIEF_PW), ("totp", auth.totp_at(confirmed.chief, int(time.time()) // 30))):
        p.fill(f"#login-{f}", v)
    p.click("#login-submit")
    near = p.locator("#today-events-list")
    expect(near).to_contain_text("Kase pidu")
    expect(near).not_to_contain_text("Võõras")
    near.get_by_text("Kase pidu").click()                      # the only press
    said = p.locator("#catering-client")
    expect(said).to_contain_text("Klient kinnitas")
    expect(said).to_contain_text("Salajane OÜ")
    expect(said).not_to_contain_text("Köök")                   # nothing is changed yet: no warning

    p.fill("#catering-guests", "90")
    expect(said).to_contain_text("Muudad kinnitatud sündmust. Köök teeb senise järgi")
    p.click("#catering-draft-save")
    expect(said).to_contain_text("Klient kinnitas versiooni v1. Köök teeb selle järgi")
    assert p.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
    if os.environ.get("SHOTS"):
        p.evaluate("window.scrollTo(0, 0)")
        p.screenshot(path=f"{os.environ['SHOTS']}/kinnitatud-{width}.png")
    p.click("#catering-back")
    p.locator("#catering-events").get_by_text("Kase pidu").first.click()
    expect(said).to_contain_text("Klient kinnitas versiooni v1.")
    p.click("#catering-copy")                                  # a copy is a new event: nobody has confirmed it
    expect(said).to_be_hidden()
    assert wrong == [], wrong
    ctx.close()


def test_the_waiter_on_a_phone_has_the_menu_right_after_choosing_a_table(browser, auth_server):
    b = auth_server.base
    with httpx.Client(base_url=b, headers=auth_server.owner_headers) as c:
        here = ok(c.get("/api/v1/admin/locations"))["locations"][0]["id"]
        w = ok(c.post("/api/v1/admin/staff", json={"display_name": "Teele", "pin": "5937", "roles": [{"role": "waiter", "location_id": here}]}))["id"]
        k = ok(c.post("/api/v1/admin/staff", json={"display_name": "Köögi Kai", "pin": "6284", "roles": [{"role": "kitchen", "location_id": here}]}))["id"]
        regs = [x["id"] for x in ok(c.get("/api/v1/admin/registers"))]
        for who in (w, k):
            ok(c.put(f"/api/v1/admin/staff/{who}/registers", json={"register_ids": regs}))
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True)
    p = ctx.new_page()
    wrong = []
    p.on("pageerror", lambda e: wrong.append(str(e)))
    # „How many are left“ may be on its way when the till is locked: its late 401 locks nobody out (AUTH.session in api()).
    p.on("response", lambda r: wrong.append((r.status, r.url)) if r.status >= 400 and not (r.status == 401 and "/left?" in r.url) else None)
    p.goto(f"{b}/one/")
    p.fill("#enroll-code", auth_server.enroll_code())
    p.click("#enroll-submit")
    login(p, "Teele", "5937")
    p.click('[data-mode="tables"]')
    cards = p.locator(".table-card:visible")
    expect(cards).to_have_count(8)
    expect(p.locator("#table-others")).to_be_hidden()
    p.evaluate("document.documentElement.style.overflowAnchor = document.body.style.overflowAnchor = 'none'")      # not every phone keeps the place by itself
    p.evaluate("window.scrollTo(0, 300)")
    cards.last.click()                                         # the last one: the page was long, now it begins with the table
    expect(cards).to_have_count(1)
    expect(cards).to_contain_text("Terrass 04")
    soup = p.locator("#product-grid .product").filter(has_text="Päevasupp")
    expect(soup).to_be_in_viewport(ratio=1)                    # no scrolling between the table and the food
    expect(cards).to_be_in_viewport(ratio=1)
    soup.click()
    expect(cards).to_contain_text("1 tk")
    if os.environ.get("SHOTS"):
        p.screenshot(path=f"{os.environ['SHOTS']}/teenindaja-laud.png")

    p.click("#table-others")                                   # the whole room again, the bill stays chosen
    expect(cards).to_have_count(8)
    expect(p.locator("#table-others")).to_be_hidden()
    p.locator(".table-card").first.click()
    expect(cards).to_have_count(1)
    expect(cards).to_contain_text("Laud 01")
    expect(p.locator("#basket-title")).to_contain_text("Laud 01")      # its bill is open: only an open one is come back to
    p.reload()                                                 # a phone that slept: back at the same table
    if p.locator("#auth-screen").is_visible():
        login(p, "Teele", "5937")
    expect(cards).to_have_count(1)
    expect(cards).to_contain_text("Laud 01")
    p.click('[data-mode="tables"]')                            # „Lauad“ is always the room
    expect(cards).to_have_count(8)
    p.set_viewport_size({"width": 1024, "height": 768})        # where there is room, nothing is folded
    cards.first.click()
    expect(p.locator("#basket-title")).to_contain_text("Laud 01")
    expect(cards).to_have_count(8)

    p.set_viewport_size({"width": 390, "height": 844})         # the food of the terrace is sent, cooked and called for
    p.click('[data-mode="tables"]')
    cards.filter(has_text="Terrass 04").click()
    p.click("#send-button")
    expect(cards).to_contain_text("Köögis")
    p.click("#lock-top")
    login(p, "Köögi Kai", "6284")
    p.locator(".ticket-start").click()
    p.locator(".ticket-ready").click()
    expect(p.locator(".ticket-ready")).to_have_text("Valmis ✓")
    p.click("#lock-top")
    login(p, "Teele", "5937")
    p.click('[data-mode="tables"]')
    cards.filter(has_text="Laud 01").click()
    others = p.locator("#table-others")
    expect(others).to_have_text("Teised lauad · 1 valmis")     # said also while the waiter is at another table
    if os.environ.get("SHOTS"):
        p.screenshot(path=f"{os.environ['SHOTS']}/teenindaja-valmis.png")
    others.click()
    cards.filter(has_text="Valmis – vii lauda").click()
    expect(cards).to_have_count(1)
    expect(cards).to_contain_text("Terrass 04")
    expect(others).to_have_text("Teised lauad")                # the waiter is at it now
    assert wrong == [], wrong
    ctx.close()


def signs_in(p, srv, name, word, code):
    p.goto(f"{srv.base}/office/")
    for f, v in (("tenant", "demo"), ("user", name), ("password", word), ("totp", code)):
        p.fill(f"#login-{f}", v)
    p.click("#login-submit")
    expect(p.locator("#office-logout")).to_be_visible()


@pytest.fixture
def worked(confirmed):
    """Yesterday's date would be another day: four hours that ended a moment ago, one cook here and one at the other place, both with pay."""
    people = "/api/v1/admin/people"
    with httpx.Client(base_url=confirmed.base, headers=confirmed.owner_headers) as c:
        places = {x["name"]: x["id"] for x in ok(c.get("/api/v1/admin/locations"))["locations"]}
        far = places.pop("Aia kohvik")
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=2)
        for n, (name, place) in enumerate((("Mari Kokk", next(iter(places.values()))), ("Kauge Kokk", far))):
            sid = ok(c.post("/api/v1/admin/staff", json={"display_name": name, "roles": [{"role": "kitchen", "location_id": place}]}))["id"]
            ok(c.post(people + "/terms", json={"request_key": f"journey-term-{n}", "staff_id": sid, "effective_at": (now - timedelta(days=9)).isoformat(),
                                               "kind": "hourly", "gross_cents": 1400, "employer_cost_bp": 13380}))
            ok(c.post(people + "/work", json={"request_key": f"journey-work-{n}", "staff_id": sid, "location_id": place, "position": "Kokk",
                "create_position": n == 0, "kind": "attendance", "status": "approved", "starts_at": (now - timedelta(hours=4)).isoformat(), "ends_at": now.isoformat()}))
    return confirmed


def in_sight(p, selector):
    """Seen without scrolling the page, and not covered or cut off by a box that scrolls inside itself."""
    p.wait_for_function("""s => { const e = document.querySelector(s); if (!e) return false; const r = e.getBoundingClientRect();
        const x = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2); return Boolean(x && e.contains(x)); }""", arg=selector)


@pytest.mark.parametrize("width,height", [(1366, 768), (390, 844)], ids=["laptop", "phone"])
def test_the_project_manager_carries_an_event_through_and_the_owner_reads_it(browser, worked, width, height):
    """From the client's call to the bills of the day, by whoever runs the place. No pay and no result for them; the owner has both."""
    confirmed = worked
    p = browser.new_context(viewport={"width": width, "height": height}).new_page()
    wrong = []
    p.on("pageerror", lambda e: wrong.append(str(e)))
    p.on("response", lambda r: wrong.append((r.status, r.url)) if r.status >= 400 else None)
    signs_in(p, confirmed, "koht", CHIEF_PW, auth.totp_at(confirmed.chief, int(time.time()) // 30))
    day = httpx.get(f"{confirmed.base}/api/v1/admin/today", headers=confirmed.owner_headers).json()["business_date"]
    p.evaluate("document.querySelector('#office-tab-catering').click()")
    p.click("#catering-draft-new")
    p.fill("#catering-title", "Suvepäevad"); p.fill("#catering-day", day); p.fill("#catering-guests", "100")
    p.fill("#catering-search", "Päevasupp"); p.locator("#catering-matches button").first.click()
    p.click("#catering-costs summary")
    p.click("#catering-work-serving"); p.keyboard.type("6")
    row = p.locator(".catering-work-row", has=p.get_by_text("Teenindus", exact=True))
    row.get_by_label("Inimesi").fill("8"); row.get_by_label("Tunni hind €").fill("14")
    expect(p.locator(".catering-work-total")).to_contain_text("48 h")
    expect(p.locator(".catering-work-total")).to_contain_text("672,00")
    p.click("#catering-offer-open")                                                 # saves and leads to the client's page
    p.fill("#offer-client-name", "Näidis OÜ"); p.click("#offer-save")
    expect(p.locator("#offer-sheet")).to_contain_text("Suvepäevad")

    p.evaluate("document.querySelector('#office-tab-today').click()")               # the day itself: one press from the first view
    p.locator("#today-events-list").get_by_text("Suvepäevad").click()
    done = p.locator("#catering-done")
    p.click("#catering-done-hours")                                                 # one press: who worked here that day
    expect(p.locator("#people-share-shifts")).to_contain_text("Mari Kokk")
    expect(p.locator("#event-hours")).not_to_contain_text("Kauge Kokk")
    p.get_by_role("button", name=re.compile("^Jaga: Mari Kokk")).click()            # the second: this event and the whole shift are filled in
    expect(p.locator("#people-share-what-1 option:checked")).to_contain_text("Suvepäevad")
    expect(p.locator("#people-share-panel")).not_to_contain_text("Võõras pidu")
    if os.environ.get("SHOTS"):
        p.screenshot(path=f"{os.environ['SHOTS']}/juht-tunnid-{width}.png")
    p.click("#people-share-save")                                                   # the third: written
    expect(done).to_contain_text("Tegelik töö · 4 h")
    expect(p.locator("#event-hours")).to_contain_text("Mari Kokk: jaotus salvestatud.")
    assert "€" not in p.locator("#event-hours").inner_text()
    p.click("#catering-done-hours")
    expect(p.locator("#people-share-shifts")).to_have_count(0)
    if width > 900:
        in_sight(p, "#event-goods-take")                                            # what the day needs is not hidden under the price
    done.locator("#event-cost-other").click(); p.keyboard.type("460"); p.keyboard.press("Enter")
    p.keyboard.type("Bänd, arve 5"); p.keyboard.press("Enter")
    expect(done.locator(".event-cost-list li")).to_contain_text("460,00")
    expect(done.locator("#catering-compare")).not_to_contain_text("Tööjõukulu")
    expect(done.locator("#catering-compare")).not_to_contain_text("Tulemus")
    assert p.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
    if os.environ.get("SHOTS"):
        done.scroll_into_view_if_needed(); p.screenshot(path=f"{os.environ['SHOTS']}/projektijuht-{width}.png")
    p.click("#office-logout"); expect(p.locator("#office-login-form")).to_be_visible()

    signs_in(p, confirmed, "owner", OWNER_PW, auth.totp_at(confirmed.env["_TOTP"], int(time.time()) // 30 + 1))
    expect(p).to_have_url(re.compile("#kontor/today$"))                             # not where the last person stopped
    p.locator("#today-events-list").get_by_text("Suvepäevad").click()
    expect(done).to_contain_text("Bänd, arve 5")
    expect(done.locator("#catering-compare")).to_contain_text("Tööjõukulu")
    expect(done.locator("#catering-compare")).to_contain_text("Tulemus")
    p.click("#catering-done-hours")                                                 # and to the working time of that day
    expect(p.locator("#people-section-share")).to_be_visible()
    expect(p.locator("#people-date")).to_have_value(day)
    assert wrong == [], wrong


def test_hours_that_are_not_saved_are_not_lost_and_what_went_elsewhere_is_the_owners(browser, worked):
    p = browser.new_context(viewport={"width": 1366, "height": 768}).new_page()
    signs_in(p, worked, "koht", CHIEF_PW, auth.totp_at(worked.chief, int(time.time()) // 30))
    p.locator("#today-events-list").get_by_text("Kase pidu").click()
    p.click("#catering-done-hours")
    p.get_by_role("button", name=re.compile("^Jaga: Mari Kokk")).click()
    expect(p.locator("#people-share-panel .people-chip").first).to_contain_text("Kase pidu")
    p.fill("#people-share-hours-1", "3")
    p.evaluate("document.querySelector('#catering-back').click()")                  # with the panel open, by keyboard or by a side press
    expect(p.locator("#catering")).to_contain_text("Muudatused on salvestamata")
    expect(p.locator("#people-share-hours-1")).to_have_value("3")
    p.click("#people-share-close")
    expect(p.locator("#people-share-panel")).to_contain_text("Jaotus on salvestamata.")
    p.click("#people-share-save")
    expect(p.locator("#catering-done")).to_contain_text("Tegelik töö · 3 h")
    expect(p.locator("#people-share-shifts")).to_contain_text("Jaotamata 1 h")

    people = "/api/v1/admin/people"                                                 # the owner gives the shift to the other place meanwhile
    with httpx.Client(base_url=worked.base, headers=worked.owner_headers) as c:
        day = ok(c.get("/api/v1/admin/today"))["business_date"]
        seen = ok(c.get(f"{people}/work-costs?date_from={day}"))
        row = next(r for r in seen["shifts"] if r["staff"] == "Mari Kokk")
        far = next(e["draft_id"] for e in seen["events"] if e["title"] == "Võõras pidu")
        ok(c.post(people + "/work-shares", json={"request_key": "journey-share-far", "series_id": row["series_id"], "work_revision": 1,
            "expected_revision": row["share_revision"], "shares": [{"kind": "event", "draft_id": far, "seconds": 3600}]}))
    p.get_by_role("button", name=re.compile("^Muuda: Mari Kokk")).click()
    p.fill("#people-share-hours-1", "2"); p.click("#people-share-save")
    expect(p.locator("#people-share-panel")).to_contain_text("Vahetust muudeti vahepeal")
    p.click("#people-share-again")
    expect(p.locator("#people-share-shifts")).to_contain_text("Osa on mujal: muudab omanik")
    expect(p.locator("#people-share-shifts")).to_contain_text("Mujal 1 h")
    expect(p.locator("#catering-done")).not_to_contain_text("Tegelik töö ·")
    expect(p.locator("body")).not_to_contain_text("Võõras")


def test_before_its_day_the_menu_of_an_event_comes_first(browser, confirmed):
    p = browser.new_context(viewport={"width": 1366, "height": 768}).new_page()
    signs_in(p, confirmed, "koht", CHIEF_PW, auth.totp_at(confirmed.chief, int(time.time()) // 30))
    p.locator("#today-events-list").get_by_text("Kase pidu").click()
    order = "[...document.querySelectorAll('.catering-work > .catering-card')].map((x) => x.id || x.className.split(' ').pop())"
    expect(p.locator("#catering-done")).to_be_visible()
    assert p.evaluate(order).index("catering-done") == 1                            # right under the name
    p.fill("#catering-day", (date.fromisoformat(p.input_value("#catering-day")) + timedelta(days=9)).isoformat())
    p.click("#catering-draft-save")
    expect(p.locator("#catering-result")).to_contain_text("v2 salvestatud")
    p.wait_for_function(f"({order}).at(-1) === 'catering-done'")
    expect(p.locator("#event-goods-take")).to_be_attached()
