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
    expect(page.locator("#event-cost-rental")).to_be_visible()                     # ahead of the day only a bill can come
    expect(page.locator("#catering-done")).not_to_contain_text("Tegelik töö")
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


def cost(page, kind, cents, source):  # noqa: F811
    page.click(f"#event-cost-{kind}")
    expect(page.locator("#event-cost-sum")).to_be_focused()
    page.keyboard.type(cents)
    page.keyboard.press("Enter")                                                   # to the empty field, and from there it is saved
    expect(page.locator("#event-cost-source")).to_be_focused()
    page.keyboard.type(source)
    page.keyboard.press("Enter")


def table(page):  # noqa: F811
    return {r.locator("th").text_content(): [t.replace("\xa0", " ") for t in r.locator("td").all_text_contents()]
            for r in page.locator("#catering-compare tbody tr").all()}


@pytest.mark.parametrize("w,h", [(1366, 768), (820, 1180), (390, 844)], ids=["laptop", "tablet", "phone"])
def test_the_bills_of_an_event_are_written_beside_its_plan(shop, w, h):  # noqa: F811
    """The invoice of the carrier and of the tables: two fields and Enter each. A wrong one is taken back and stays to be read."""
    page = shop.page  # noqa: F811
    page.set_viewport_size({"width": w, "height": h})
    ident = shop.ids["Kase pulmad"]
    old = shop.c.get(f"{C}/drafts/{ident}").json()
    asked = {**old["request"], "costs": {"labour": 10000, "transport": 20000, "rental": None, "packaging": 6000, "other": 0, "overhead": 0}}
    seen = shop.post(C + "/preview", asked, 200)
    shop.post(C + "/drafts", {"draft_id": ident, "expected_revision": 1, "request_key": str(uuid.uuid4()), "title": "Kase pulmad", "preview": asked,
                              "estimate_hash": seen["estimate_hash"]})
    give(shop, "Kase pulmad", 6 * 3600)
    open_event(page, "Kase pulmad")
    expect(page.locator("#catering-done")).to_contain_text("Kaup ja kirjutamata kulud on plaani (v2) järgi.")
    cost(page, "transport", "180,50", "Kiirvedu, arve 17")
    rows = page.locator(".event-cost-list li")
    expect(rows).to_have_count(1)
    expect(page.locator(".event-cost-form")).to_have_count(0)
    page.click("#event-cost-rental")
    page.fill("#event-cost-sum", "4x")
    page.click("#event-cost-save")
    expect(page.locator(".event-cost-form")).to_contain_text("Kirjuta summa eurodes")
    page.fill("#event-cost-sum", "400")
    page.click("#event-cost-save")
    expect(page.locator(".event-cost-form")).to_contain_text("kellelt või mis arve")
    page.fill("#event-cost-source", "Lauad ja toolid OÜ, arve 3")
    expect(page.locator(".event-cost-form [role=alert]")).to_be_empty()            # what was said is put right
    fits(page)
    page.locator(".event-cost-form").scroll_into_view_if_needed()
    shot(page, f"event-cost-form-{w}")
    page.click("#event-cost-save")
    expect(rows).to_have_count(2)
    now = table(page)
    assert (now["Transport"], now["Rent ja inventar"], now["Pakendid"]) == (["200,00 €", "180,50 €"], ["—", "400,00 €"], ["60,00 €", "—"])
    page.get_by_role("button", name="Võta tagasi: Rent ja inventar, Lauad ja toolid OÜ, arve 3").click()
    page.fill("#event-cost-why", "vale sündmus")
    page.keyboard.press("Enter")
    expect(rows.filter(has_text="Tagasi võetud: vale sündmus")).to_have_count(1)
    assert "Rent ja inventar" not in table(page)
    page.locator("#catering-done").scroll_into_view_if_needed()
    fits(page)
    shot(page, f"event-cost-{w}")


def test_a_lost_answer_a_double_press_and_the_same_bill_twice(shop):  # noqa: F811
    page = shop.page  # noqa: F811
    open_event(page, "Kase pulmad")
    rows = page.locator(".event-cost-list li")
    page.route("**/costs", lambda r: (r.fetch(), r.abort()))                       # it was written, the answer was lost
    cost(page, "transport", "180", "Kiirvedu, arve 17")
    expect(page.locator(".event-cost-form")).to_contain_text("Vastus jäi saamata")
    expect(page.locator("#event-cost-source")).to_have_value("Kiirvedu, arve 17")
    page.unroute("**/costs")
    page.click("#event-cost-save")
    expect(rows).to_have_count(1)
    cost(page, "transport", "180", "kiirvedu, arve 17")                            # is it the same paper again?
    expect(page.locator(".event-cost-form")).to_contain_text("juba kirjas")
    expect(rows).to_have_count(1)
    page.click("#event-cost-twice")
    expect(rows).to_have_count(2)
    page.click("#event-cost-other")
    page.fill("#event-cost-sum", "0")
    page.fill("#event-cost-source", "ei olnud")
    page.locator("#event-cost-save").evaluate("(b) => { b.click(); b.click(); }")
    expect(rows).to_have_count(3)
    page.wait_for_timeout(300)
    expect(rows).to_have_count(3)
    page.click("#event-cost-packaging")                                            # half-written words are not lost on the way out
    page.fill("#event-cost-sum", "12")
    page.click("#catering-back")
    expect(page.locator("#catering")).to_contain_text("Lahkumiseks vajuta")
    expect(page.locator("#event-cost-sum")).to_have_value("12")
    page.fill("#catering-guests", "120")                                           # nor when the event itself is saved meanwhile
    expect(page.locator("#catering-draft-save")).to_be_enabled()
    with page.expect_response(lambda r: r.url.endswith("/result")):
        page.click("#catering-draft-save")
    expect(page.locator("#event-cost-sum")).to_have_value("12")
    page.fill("#event-cost-source", "Pakend OÜ")
    page.click("#event-cost-save")
    expect(rows).to_have_count(4)
