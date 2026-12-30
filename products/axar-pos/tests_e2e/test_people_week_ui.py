"""An owner makes a week and approves yesterday: whole jobs through the real office, synthetic people only."""
import re
import time
import uuid
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest
from playwright.sync_api import expect

from axar_pos import auth
from conftest import HEADERS
from people_views import go, on_day
from test_inventory_ui import page  # noqa: F401
from test_server_auth import OWNER_PW, auth_server, login, till  # noqa: F401

P = "/api/v1/admin/people"
Z = ZoneInfo("Europe/Tallinn")


def key():
    return str(uuid.uuid4())


def at(day, clock, plus=0):
    return datetime.fromisoformat(f"{day + timedelta(days=plus)}T{clock}").replace(tzinfo=Z).isoformat()


@pytest.fixture
def shop(page):  # noqa: F811
    """Two places, three people with pay, the week open. Everything here is in the next week, so no hour is in the past."""
    c = httpx.Client(base_url=page.srv.base, headers={**HEADERS, "X-Role": "manager"}, timeout=60)

    def post(path, data):
        r = c.post(path, json=data)
        assert r.status_code == 201, r.text
        return r.json()
    x = c.get("/api/v1/admin/locations").json()["locations"][0]["id"]
    y = post("/api/v1/admin/locations", {"code": "WEEK-T", "name": "Tiiger"})["id"]
    today = date.fromisoformat(c.get("/api/v1/admin/today").json()["business_date"])
    monday = today - timedelta(days=today.weekday()) + timedelta(days=7)
    job = post(P + "/positions", {"name": "Teenindaja", "request_key": key()})["id"]

    def person(name, cents=1000):
        sid = post("/api/v1/admin/staff", {"display_name": name, "roles": [{"role": "cashier", "location_id": x}]})["id"]
        post(P + "/terms", {"request_key": key(), "staff_id": sid, "effective_at": at(monday - timedelta(days=30), "00:00"), "kind": "hourly",
                            "gross_cents": cents, "employer_cost_bp": 13380})
        return sid

    def shift(sid, place, day, start, end, status="draft", night=0, **more):
        return {"request_key": key(), "staff_id": sid, "location_id": place, "position": "Teenindaja", "position_id": job, "kind": "plan",
                "status": status, "starts_at": at(day, start), "ends_at": at(day, end, night), **more}

    def plans(first=monday):
        return [r for r in c.get(P + "/work", params={"business_date": str(first), "days": 7, "calendar": True}).json()
                if r["kind"] == "plan" and r["status"] != "cancelled"]
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    ids = {n: person(n, cents) for n, cents in (("Anu Kask", 1000), ("Mati Tamm", 1200), ("Tiia Oja", 1100))}

    def show():
        page.goto(page.srv.base + "/office/")
        page.click("#office-tab-people-costs")
        page.locator("#people-week").wait_for()
        page.click("#people-week-next")
        expect(page.locator(".people-week-label")).to_contain_text(f"{monday.day}.{monday.month}")
    yield SimpleNamespace(c=c, post=post, x=x, y=y, monday=monday, ids=ids, shift=shift, plans=plans, person=person, show=show, page=page)
    assert errors == []
    c.close()


def line(page, name):  # noqa: F811
    return page.locator("#people-week tbody tr", has_text=name)


def euros(text):
    return round(float(re.sub(r"[^\d,]", "", text).replace(",", ".")) * 100)


def new_shift(page, name, day=0):  # noqa: F811
    line(page, name).locator("td").nth(day).get_by_role("button", name="+ vahetus", exact=True).click()
    expect(page.locator("#people-panel")).to_be_visible()


def fill(page, place, start, end):  # noqa: F811
    page.select_option("#people-work-place", str(place))
    page.fill("#people-work-job", "Teenindaja")
    page.fill("#people-work-start", start)
    page.fill("#people-work-end", end)


def test_copy_last_week_and_publish_it_names_what_was_left_out(shop):
    page, before = shop.page, shop.monday - timedelta(days=7)
    anu, mati, tiia = shop.ids.values()
    shop.post(P + "/work-batch", {"items": [shop.shift(anu, shop.x, before, "08:00", "16:00", "approved"), shop.shift(mati, shop.y, before, "10:00", "18:00", "approved"),
        shop.shift(tiia, shop.y, before + timedelta(days=2), "12:00", "20:00", "approved")]})
    shop.show()
    page.click("#people-week-copy")
    expect(page.locator("#people-week-bulk")).to_contain_text("3 vahetust mustanditeks")
    assert shop.plans() == []                                                     # said first, done after
    page.click("#people-bulk-go")
    expect(page.locator("#people-bulk-result")).to_contain_text("Kopeeritud 3 vahetust.")
    made = shop.plans()
    assert {r["status"] for r in made} == {"draft"}
    assert sorted(r["starts_at"] for r in made) == sorted(datetime.fromisoformat(at(shop.monday + timedelta(days=d), t)).astimezone(ZoneInfo("UTC")).isoformat()
        for d, t in ((0, "08:00"), (0, "10:00"), (2, "12:00")))
    page.click("#people-week-copy")                                               # a second copy has nothing to add
    expect(page.locator("#people-week-bulk")).to_contain_text("juba olemas")
    # The same money in two places: the week's foot and the day's result.
    monday = page.locator("#people-week-cost td").first
    plan = {r["location_id"]: r for r in shop.c.get(P + "/day-result", params={"business_date": str(shop.monday)}).json()["places"]}
    assert euros(monday.inner_text()) == plan[shop.x]["planned_labour_cents"] + plan[shop.y]["planned_labour_cents"] > 0
    for place in (shop.x, shop.y):                                                # the filter's sum is the sum that is shown
        page.select_option("#people-week-place", str(place))
        assert euros(monday.inner_text()) == plan[place]["planned_labour_cents"]
    page.select_option("#people-week-place", "")
    # Somebody changes one of them between the question and the press: that one is not published unseen.
    page.click("#people-week-publish")
    expect(page.locator("#people-week-bulk")).to_contain_text("Avaldan 3 vahetust, 3 töötajat")
    changed = next(r for r in made if r["staff_id"] == tiia)
    shop.post(P + "/work", {**shop.shift(tiia, shop.y, shop.monday + timedelta(days=2), "12:00", "21:00"), "series_id": changed["series_id"], "expected_revision": 1})
    page.click("#people-bulk-go")
    note = page.locator("#people-bulk-result")
    expect(note).to_contain_text("Avaldatud 2 vahetust. Tagasi lükatud 1.")
    expect(note).to_contain_text("Tiia Oja K")
    expect(note).to_contain_text("Vahetust muudeti vahepeal")
    assert sorted(r["status"] for r in shop.plans()) == ["approved", "approved", "draft"]
    expect(page.locator("#people-week-publish")).to_have_text("Avalda nädal (1)")


def test_the_same_shift_on_several_days_double_press_and_a_lost_answer(shop):
    page = shop.page
    shop.show()
    new_shift(page, "Anu Kask")
    fill(page, shop.x, "8", "1630")
    for n in (1, 3):
        page.check(f"#people-also-{n}")
    lost = []

    def lose(route):                                                              # the server did it, nobody heard
        if lost:
            return route.continue_()
        lost.append(1)
        route.fetch()
        return route.abort()
    page.route("**/people/work-batch", lose)
    page.dblclick("#people-work-save")
    expect(page.locator("#people-panel [role=alert]")).to_be_visible()
    assert len(lost) == 1 and len(shop.plans()) == 3
    expect(page.locator("#people-work-start")).to_have_value("08:00")             # what was typed is still there
    page.dblclick("#people-work-save")
    expect(page.locator("#people-panel")).to_have_count(0)
    assert sorted(datetime.fromisoformat(r["starts_at"]).astimezone(Z).strftime("%a %H:%M") for r in shop.plans()) == ["Mon 08:00", "Thu 08:00", "Tue 08:00"]
    assert {r["revision"] for r in shop.plans()} == {1}


def test_a_night_shift_goes_over_midnight_and_short_rest_is_seen_in_the_week_planned(shop):
    page = shop.page
    sunday = shop.monday - timedelta(days=1)
    shop.post(P + "/work", shop.shift(shop.ids["Anu Kask"], shop.y, sunday, "16:00", "23:00"))
    shop.show()
    new_shift(page, "Mati Tamm", 1)
    fill(page, shop.x, "22", "6")
    page.locator("#people-work-end").blur()
    expect(page.locator("#people-work-length")).to_contain_text("8 h · lõpeb järgmisel päeval")
    page.click("#people-work-save")
    expect(page.locator("#people-panel")).to_have_count(0)
    cells = line(page, "Mati Tamm").locator("td")
    expect(cells.nth(1)).to_contain_text("22:00–24:00")
    expect(cells.nth(2)).to_contain_text("00:00–06:00")
    expect(cells.nth(2)).to_contain_text("(jätkub)")
    expect(line(page, "Mati Tamm").locator("th")).to_contain_text("8 h")
    new_shift(page, "Anu Kask")
    fill(page, shop.x, "7", "12")
    page.click("#people-work-save")
    early = line(page, "Anu Kask").locator("td").first
    expect(early).to_contain_text("puhkeaeg alla 11 h")
    expect(early).to_contain_text("eelmine vahetus P 16:00–23:00 Tiiger")


def test_a_refusal_keeps_what_was_typed_and_closing_asks(shop):
    page = shop.page
    shop.post(P + "/work", shop.shift(shop.ids["Tiia Oja"], shop.y, shop.monday, "10:00", "14:00"))
    shop.show()
    new_shift(page, "Tiia Oja")
    fill(page, shop.x, "12", "18")
    page.click("#people-work-save")
    expect(page.locator("#people-panel")).to_contain_text("juba teine vahetus")
    expect(page.locator("#people-work-end")).to_have_value("18:00")
    page.click("#people-work-cancel")
    expect(page.locator("#people-panel")).to_contain_text("Vahetus on salvestamata.")
    page.fill("#people-work-start", "14")                                         # the person goes on instead
    page.click("#people-work-save")
    expect(page.locator("#people-panel")).to_have_count(0)
    assert len(shop.plans()) == 2


def test_a_big_week_goes_in_parts_and_is_finished_after_a_cut(shop):
    page, before = shop.page, shop.monday - timedelta(days=7)
    people = [shop.person(f"Abiline {n:02d}") for n in range(20)]
    items = [shop.shift(sid, shop.x, before + timedelta(days=d), "09:00", "15:00") for sid in people for d in range(6)]
    assert shop.post(P + "/work-batch", {"items": items})["refused"] == []
    shop.show()
    page.click("#people-week-copy")
    sent = []

    def cut(route):
        body = [r["request_key"] for r in route.request.post_data_json["items"]]
        sent.append(body)
        answer = route.fetch(timeout=60000)
        if len(sent) == 2:                                                        # the last part arrived, its answer did not
            route.abort()
        else:
            route.fulfill(response=answer)
    page.route("**/people/work-batch", cut)
    page.click("#people-bulk-go")
    expect(page.locator("#people-bulk-progress")).to_have_text(re.compile(r"Salvestan… \d+ / 120"))
    expect(page.locator("#people-week-bulk")).to_contain_text("Salvestatud 100 / 120", timeout=60000)
    page.click("#people-bulk-go")
    expect(page.locator("#people-bulk-result")).to_contain_text("Kopeeritud 120 vahetust.", timeout=60000)
    assert [len(b) for b in sent] == [100, 20, 100, 20] and sent[:2] == sent[2:]
    assert len(shop.plans()) == 120


def test_the_whole_week_on_a_phone(shop):
    page = shop.page
    page.set_viewport_size({"width": 390, "height": 844})
    shop.show()
    page.locator(f'.people-day-tabs [data-day="{shop.monday + timedelta(days=4)}"]').click()
    add = line(page, "Mati Tamm").get_by_role("button", name="+ vahetus", exact=True).locator("visible=true")
    expect(add).to_have_count(1)                                                  # one day at a time
    add.click()
    fill(page, shop.y, "10", "18")
    page.click("#people-work-save")
    expect(line(page, "Mati Tamm")).to_contain_text("10:00–18:00")
    page.click("#people-week-publish")
    page.click("#people-bulk-go")
    expect(page.locator("#people-bulk-result")).to_contain_text("Avaldatud 1 vahetust.")
    assert [r["status"] for r in shop.plans()] == ["approved"]
    assert page.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0


def test_yesterday_is_approved_in_two_presses(browser, auth_server, till):  # noqa: F811
    """A real clock: who fits the plan goes in one press with everybody else, who does not is looked at alone."""
    base, h = auth_server.base, auth_server.owner_headers

    def post(path, data):
        r = httpx.post(base + path, headers=h, json=data)
        assert r.status_code == 201, r.text
        return r.json()
    loc = httpx.get(base + "/api/v1/admin/locations", headers=h).json()["locations"][0]["id"]
    now = datetime.now(Z).replace(microsecond=0)
    for name, minutes in (("Kati", 5), ("Mart", 120)):
        sid = auth_server.staff[name]
        post(P + "/terms", {"request_key": key(), "staff_id": sid, "effective_at": (now - timedelta(hours=1)).isoformat(), "kind": "hourly", "gross_cents": 6000, "employer_cost_bp": 10000})
        post(P + "/work", {"request_key": key(), "staff_id": sid, "location_id": loc, "position": "Kokk", "create_position": True, "kind": "plan", "status": "approved",
                           "starts_at": (now - timedelta(minutes=1)).isoformat(), "ends_at": (now + timedelta(minutes=minutes)).isoformat()})
    for name, pin in (("Kati", "4829"), ("Mart", "7351")):
        login(till, name, pin)
        till.locator('[data-mode="manager"]').click()
        till.click("#clock-start")
        expect(till.locator("#clock-end")).to_be_visible()
        till.wait_for_timeout(1200)
        till.click("#clock-end")
        expect(till.locator("#clock-start")).to_be_visible()
        till.click("#lock-button")
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    office = ctx.new_page()
    office.goto(base + "/office/")
    office.fill("#login-tenant", "demo")
    office.fill("#login-user", "owner")
    office.fill("#login-password", OWNER_PW)
    office.fill("#login-totp", auth.totp_at(auth_server.env["_TOTP"], int(time.time()) // 30 + 1))
    office.click("#login-submit")
    expect(office.locator("#today-figures")).to_be_visible()
    office.click("#office-tab-people-costs")
    go(office, "work")
    on_day(office, office.locator("#people-date").input_value())
    everybody = office.locator("#people-time-approve-all")
    expect(everybody).to_have_text("Kinnita kõik plaaniga klappivad (1)")
    office.set_viewport_size({"width": 390, "height": 844})
    assert office.evaluate("document.documentElement.scrollWidth - innerWidth") <= 0
    office.set_viewport_size({"width": 1280, "height": 900})
    everybody.dblclick()
    expect(office.locator("#people-time-note")).to_contain_text("Kinnitatud 1.")
    expect(everybody).to_have_count(0)
    mart = office.locator("#people-work tr", has_text="Mart")
    expect(mart).to_contain_text("lõpp −120 min")                                 # the difference is said, not hidden
    mart.get_by_role("button", name="Kinnita", exact=True).click()
    expect(office.locator("#people-section-work + p")).to_contain_text("Ootab sind 0 · kinnitatud 2 vahetust")
    day = office.locator("#people-date").input_value()
    work = httpx.get(base + P + "/work", params={"business_date": day}, headers=h).json()
    assert sorted((r["kind"], r["status"], r["revision"]) for r in work) == [("attendance", "approved", 2)] * 2 + [("plan", "approved", 1)] * 2
    ctx.close()


def test_a_shift_that_is_over_without_any_time_is_counted(shop):
    """Nobody is paid for it until somebody says what happened: it is named beside what waits for an approval."""
    page, day = shop.page, shop.monday - timedelta(days=14)
    shop.post(P + "/work", shop.shift(shop.ids["Anu Kask"], shop.x, day, "10:00", "14:00", "approved"))
    shop.post(P + "/work", shop.shift(shop.ids["Mati Tamm"], shop.x, day, "10:00", "14:00"))          # a draft: never told to anybody
    page.goto(page.srv.base + "/office/")
    page.click("#office-tab-people-costs")
    page.click("#people-nav-work")
    on_day(page, str(day))
    expect(page.locator("#people-section-work + p")).to_contain_text("Ootab sind 0 · tööaeg registreerimata 1 · kinnitatud 0")
