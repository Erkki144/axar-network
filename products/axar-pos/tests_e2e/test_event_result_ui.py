"""An event's plan and the work really done for it, seen where the event is (#415 W2). Synthetic people and events only."""
import uuid

import pytest
from playwright.sync_api import expect

from test_inventory_ui import page  # noqa: F401
from test_people_shares_ui import P, fits, shop, shot  # noqa: F401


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
    expect(rows.nth(0)).to_contain_text("75,00 €")
    expect(rows.nth(0).locator("td").first).to_have_text("Puudub")                 # nobody planned the work: not nothing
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
