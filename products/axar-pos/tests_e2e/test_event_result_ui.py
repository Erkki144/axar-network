"""An event's plan and the work really done for it, seen where the event is (#415 W2). Synthetic people and events only."""
import uuid

import pytest
from playwright.sync_api import expect

from test_inventory_ui import page  # noqa: F401
from test_people_shares_ui import C, P, fits, shop, shot  # noqa: F401


def give(shop, title, seconds, rev=0, more=()):  # noqa: F811
    shop.post(P + "/work-shares", {"request_key": str(uuid.uuid4()), "series_id": shop.first["series_id"], "work_revision": 1, "expected_revision": rev,
                                   "shares": [{"kind": "event", "draft_id": shop.ids[title], "seconds": seconds}, *more]})


def open_event(page, title, answered=True):  # noqa: F811
    page.goto(page.srv.base + "/office/")
    page.click("#office-tab-catering")
    with page.expect_event("requestfinished" if answered else "requestfailed", lambda r: "/admin/catering/drafts/" in r.url):
        page.get_by_role("button", name=title, exact=True).click()
    expect(page.locator("#catering-draft-save")).to_be_enabled()
    expect(page.locator(".catering-first")).to_be_visible()


@pytest.mark.parametrize("w,h", [(1366, 768), (820, 1180), (390, 844)], ids=["laptop", "tablet", "phone"])
def test_the_work_done_is_read_beside_the_plan(shop, w, h):  # noqa: F811
    page = shop.page  # noqa: F811
    page.set_viewport_size({"width": w, "height": h})
    give(shop, "Kase pulmad", 6 * 3600, more=[{"kind": "sales_place", "location_id": shop.x, "seconds": 7200}])
    open_event(page, "Kase pulmad")
    done = page.locator("#catering-done")
    expect(done).to_contain_text("Tegelik töö · 6 h")
    expect(done).to_contain_text("Anu Kask")
    rows = page.locator("#catering-compare tbody tr")
    expect(rows.nth(0)).to_have_text("Töötunnid—6 h")                              # the hours were not planned
    expect(rows.nth(1)).to_contain_text("75,00 €")
    expect(rows.nth(1).locator("td").first).to_have_text("Puudub")                 # nobody planned the work: not nothing
    done.scroll_into_view_if_needed()
    fits(page)
    shot(page, f"event-result-{w}")


def test_an_event_without_hours_leads_to_the_day_and_one_ahead_is_silent(shop):  # noqa: F811
    page = shop.page  # noqa: F811
    open_event(page, "Kevadpidu")
    expect(page.locator("#catering-done")).to_be_hidden()
    open_event(page, "Kase pulmad")
    expect(page.locator("#catering-done")).to_contain_text("Kellegi tööaega ei ole")
    page.fill("#catering-guests", "120")
    page.click("#catering-done-hours")                                             # typed work is not lost on the way
    expect(page.locator("#catering")).to_contain_text("Salvesta enne")
    expect(page.locator("#catering-guests")).to_have_value("120")
    page.reload()
    open_event(page, "Kase pulmad")
    page.click("#catering-done-hours")
    expect(page.locator("#people-section-share")).to_be_visible()
    expect(page.locator("#people-date")).to_have_value(shop.c.get("/api/v1/admin/today").json()["business_date"])


def test_a_failed_answer_can_be_asked_again_and_no_right_hides_it(shop):  # noqa: F811
    page = shop.page  # noqa: F811
    give(shop, "Kase pulmad", 3600)
    page.route("**/admin/catering/drafts/*/result", lambda r: r.abort())
    open_event(page, "Kase pulmad", answered=False)
    again = page.locator("#catering-done-again")
    expect(again).to_be_visible()
    page.unroute("**/admin/catering/drafts/*/result")
    again.click()
    expect(page.locator("#catering-done")).to_contain_text("Tegelik töö · 1 h")
    page.route("**/admin/catering/drafts/*/result", lambda r: r.fulfill(status=403, json={"error": "forbidden", "message": "no"}))
    open_event(page, "Kase pulmad")
    expect(page.locator("#catering-done")).to_be_hidden()


@pytest.mark.parametrize("w,h", [(1366, 768), (390, 844)], ids=["laptop", "phone"])
def test_planned_and_done_hours_are_read_by_stage(shop, w, h):  # noqa: F811
    """Two cooks for five hours were planned; Anu cooked four and cleaned one, which nobody had planned."""
    page = shop.page  # noqa: F811
    page.set_viewport_size({"width": w, "height": h})
    ident = shop.ids["Kase pulmad"]
    old = shop.c.get(f"{C}/drafts/{ident}").json()
    asked = {**old["request"], "costs": {**{k: 0 for k in old["request"]["costs"]}, "labour": None},
             "work": [{"stage": "cooking", "people": 2, "seconds": 5 * 3600, "hourly_cents": 1400}]}
    seen = shop.post(C + "/preview", asked, 200)
    shop.post(C + "/drafts", {"draft_id": ident, "expected_revision": 1, "request_key": str(uuid.uuid4()), "title": "Kase pulmad", "preview": asked,
                              "estimate_hash": seen["estimate_hash"]})
    more = [{"kind": "event", "draft_id": ident, "activity": "cleaning", "seconds": 3600}]
    shop.post(P + "/work-shares", {"request_key": str(uuid.uuid4()), "series_id": shop.first["series_id"], "work_revision": 1, "expected_revision": 0,
                                   "shares": [{"kind": "event", "draft_id": ident, "activity": "cooking", "seconds": 4 * 3600}, *more]})
    open_event(page, "Kase pulmad")
    rows = page.locator("#catering-compare tbody tr")
    expect(rows.nth(3)).to_contain_text("Tööjõukulu")
    assert [t.replace("\xa0", " ") for t in rows.all_text_contents()[:4]] == ["Töötunnid10 h5 h", "Köök10 h4 h", "Koristus—1 h", "Tööjõukulu140,00 €62,50 €"]
    page.locator("#catering-done").scroll_into_view_if_needed()
    fits(page)
    shot(page, f"event-stages-{w}")
