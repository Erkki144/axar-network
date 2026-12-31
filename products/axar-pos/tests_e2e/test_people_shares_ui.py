"""The owner says what a shift was for: whole jobs through the real office, synthetic people and events only (#415 W1)."""
import os
import uuid
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest
from playwright.sync_api import expect

from conftest import HEADERS
from test_inventory_ui import page  # noqa: F401

P, C, Z = "/api/v1/admin/people", "/api/v1/inventory/catering", ZoneInfo("Europe/Tallinn")


def at(day, clock):
    return datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=Z).isoformat()


@pytest.fixture
def shop(page):  # noqa: F811
    """Yesterday Anu cooked eight hours. An event cannot be saved into the past: one is today, the other in three weeks."""
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    c = httpx.Client(base_url=page.srv.base, headers={**HEADERS, "X-Role": "manager"}, timeout=60)

    def post(path, data, code=201):
        r = c.post(path, json=data)
        assert r.status_code == code, r.text
        return r.json()
    x = c.get("/api/v1/admin/locations").json()["locations"][0]["id"]
    y = post("/api/v1/admin/locations", {"code": "SHARE-T", "name": "Tiiger"})["id"]
    day = date.fromisoformat(c.get("/api/v1/admin/today").json()["business_date"]) - timedelta(days=1)
    job = post(P + "/positions", {"name": "Kokk", "request_key": str(uuid.uuid4())})["id"]
    sid = post("/api/v1/admin/staff", {"display_name": "Anu Kask", "roles": [{"role": "cashier", "location_id": x}]})["id"]
    post(P + "/terms", {"request_key": str(uuid.uuid4()), "staff_id": sid, "effective_at": at(day - timedelta(days=30), "00:00"), "kind": "hourly",
                        "gross_cents": 1000, "employer_cost_bp": 12500})

    def shift(end="16:00", **more):
        return post(P + "/work", {"request_key": str(uuid.uuid4()), "staff_id": sid, "location_id": x, "position": "Kokk", "position_id": job,
                                  "kind": "attendance", "status": "approved", "starts_at": at(day, "08:00"), "ends_at": at(day, end), **more})
    first = shift()
    wh = c.get("/api/v1/inventory/warehouses").json()[0]["id"]
    dish = next(p["id"] for p in c.get("/api/v1/products").json() if p["name"] == "Kohv")

    def event(title, when):
        ask = {"warehouse_id": wh, "event_date": str(when), "guests": 100, "lines": [{"product_id": dish, "count": 100}]}
        seen = post(C + "/preview", ask, 200)
        return post(C + "/drafts", {"draft_id": None, "expected_revision": 0, "request_key": str(uuid.uuid4()), "title": title, "preview": ask,
                                    "estimate_hash": seen["estimate_hash"]})["draft_id"]
    ids = {"Kase pulmad": event("Kase pulmad", day + timedelta(days=1)), "Kevadpidu": event("Kevadpidu", day + timedelta(days=20))}

    def costs():
        return c.get(P + "/work-costs", params={"date_from": str(day)}).json()

    def show():
        page.goto(page.srv.base + "/office/")
        page.click("#office-tab-people-costs")
        page.click("#people-nav-share")
        page.locator("#people-section-share").wait_for()
        page.fill("#people-date", str(day))
        page.locator("#people-date").dispatch_event("change")
        expect(page.locator("#people-share-shifts")).to_be_visible()
    yield SimpleNamespace(c=c, post=post, x=x, y=y, day=day, shift=shift, first=first, ids=ids, costs=costs, show=show, page=page)
    assert errors == []
    c.close()


def parts(page):  # noqa: F811
    return page.locator("#people-share-parts > div")


def shot(page, name):  # noqa: F811
    if os.environ.get("SHOTS"):
        page.screenshot(path=f"{os.environ['SHOTS']}/{name}.png")


def fits(page):  # noqa: F811
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


@pytest.mark.parametrize("w,h", [(1366, 768), (390, 844)], ids=["laptop", "phone"])
def test_a_shift_is_divided_and_the_sums_are_seen(shop, w, h):
    page = shop.page
    page.set_viewport_size({"width": w, "height": h})
    shop.show()
    expect(page.locator("#people-share-costs")).to_contain_text("Jaotamata")
    fits(page)
    page.locator("#people-share-shifts").get_by_role("button", name="Jaga: Anu Kask").click()
    panel = page.locator("#people-share-panel")
    expect(parts(page)).to_have_count(1)                                          # the whole shift stands ready
    expect(parts(page).locator("input")).to_have_value("8")
    page.get_by_role("button", name="Kogu vahetus: Kase pulmad").click()
    parts(page).locator("input").fill("3")
    parts(page).locator("select").nth(1).select_option("cooking")
    expect(page.locator("#people-share-left")).to_contain_text("jaotamata 5 h")
    page.click("#people-share-add")
    two = parts(page).nth(1)
    expect(two.locator("input")).to_have_value("5")                               # what is left is filled in
    two.locator("select").first.select_option(f"sales_place:{shop.x}")
    two.locator("input").fill("2:00")
    page.click("#people-share-add")
    three = parts(page).nth(2)
    three.locator("select").first.select_option(f"event:{shop.ids['Kase pulmad']}")
    three.locator("select").nth(1).select_option("serving")
    expect(page.locator("#people-share-left")).to_contain_text("Kogu vahetus 8 h on jaotatud")
    fits(page)
    expect(page.locator("#people-share-left")).to_be_in_viewport(ratio=1)         # what is left stays in sight
    shot(page, f"share-panel-{w}")
    page.locator("#people-share-save").dblclick()
    expect(panel).to_have_count(0)
    expect(page.locator("#people-share-costs tbody tr").first).to_contain_text("Kase pulmad")
    expect(page.locator("#people-share-costs")).to_contain_text("75,00 €")
    expect(page.locator("#people-share-costs")).to_contain_text("25,00 €")
    expect(page.locator("#people-share-shifts")).to_contain_text("Kase pulmad (köök) 3 h")
    shot(page, f"share-view-{w}")
    now = shop.costs()
    assert now["shifts"][0]["share_revision"] == 1 and sum(c["employer_cost_cents"] for c in now["carriers"]) == 10000
    page.reload()
    page.click("#people-nav-share")
    expect(page.locator("#people-share-costs")).to_be_visible()
    fits(page)
    page.fill("#people-date", str(shop.day))
    page.locator("#people-date").dispatch_event("change")
    monday = shop.day - timedelta(days=shop.day.weekday())
    page.click("#people-day-prev")                                                # the arrows go by the period
    expect(page.locator("#people-date")).to_have_value(str(monday - timedelta(days=7)))
    page.select_option("#people-share-period", "month")
    page.click("#people-day-next")
    after = (monday - timedelta(days=7)).replace(day=1) + timedelta(days=31)
    expect(page.locator("#people-date")).to_have_value(str(after.replace(day=1)))


def test_a_lost_answer_a_wrong_field_and_unsaved_work(shop):
    page = shop.page
    shop.show()
    page.locator("#people-share-shifts").get_by_role("button", name="Jaga: Anu Kask").click()
    page.click("#people-share-save")
    msg = page.locator("#people-share-panel [role=alert]")
    expect(msg).to_contain_text("Vali, mille jaoks")
    expect(parts(page).locator("select").first).to_be_focused()
    parts(page).locator("select").first.select_option(f"transport:{shop.y}")
    parts(page).locator("input").fill("9")
    page.keyboard.press("Enter")
    expect(msg).to_contain_text("pikemad kui vahetus")
    parts(page).locator("input").fill("kaks")
    page.click("#people-share-save")
    expect(msg).to_contain_text("2,5 või 2:30")
    parts(page).locator("input").fill("2,5")
    page.click("#people-nav-work")                                                # going away asks first
    expect(page.locator("#people-share-panel")).to_contain_text("Jaotus on salvestamata.")
    lost = []

    def lose(route):
        if lost:
            return route.continue_()
        lost.append(route.fetch().status)
        return route.abort()
    page.route("**/people/work-shares", lose)
    page.click("#people-share-save")
    expect(msg).to_be_visible()
    expect(parts(page).locator("input")).to_have_value("2,5")
    page.click("#people-share-save")
    expect(page.locator("#people-share-panel")).to_have_count(0)
    [row] = shop.costs()["shifts"]
    assert lost == [201] and (row["share_revision"], row["left_seconds"]) == (1, 19800)


def test_a_shortened_shift_asks_and_another_office_is_not_written_over(shop):
    page = shop.page
    said = {"series_id": shop.first["series_id"], "work_revision": 1, "expected_revision": 0, "request_key": str(uuid.uuid4()),
            "shares": [{"kind": "event", "draft_id": shop.ids["Kase pulmad"], "seconds": 8 * 3600}]}
    shop.show()
    page.locator("#people-share-shifts").get_by_role("button", name="Jaga: Anu Kask").click()
    parts(page).locator("select").first.select_option(f"production:{shop.x}")
    shop.post(P + "/work-shares", said)                                           # the other office was first
    page.click("#people-share-save")
    expect(page.locator("#people-share-panel [role=alert]")).to_contain_text("muudeti vahepeal")
    page.click("#people-share-again")
    expect(page.locator("#people-share-panel")).to_have_count(0)
    expect(page.locator("#people-share-shifts")).to_contain_text("Kase pulmad 8 h")
    shop.shift("15:00", series_id=shop.first["series_id"], expected_revision=1, correction_note="Lahkus varem")
    page.click("#people-refresh")
    expect(page.locator("#people-share-shifts")).to_contain_text("Vaata jaotus üle")
    page.locator("#people-share-shifts").get_by_role("button", name="Muuda: Anu Kask").click()
    expect(page.locator("#people-share-left")).to_contain_text("1 h pikemad")
    parts(page).locator("input").fill("7")
    page.click("#people-share-save")
    expect(page.locator("#people-share-panel")).to_have_count(0)
    [row] = shop.costs()["shifts"]
    assert (row["share_revision"], row["to_review"], row["left_seconds"]) == (2, False, 0)
