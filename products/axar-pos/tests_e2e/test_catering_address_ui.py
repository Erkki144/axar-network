"""Back on a phone goes one step back inside catering, a reload stays, and a saved link opens the event or its offer."""
import re

import pytest
from playwright.sync_api import expect
from test_catering_whole_job_ui import dish, new_event, start
from test_inventory_ui import page  # noqa:F401

LIST, NEW = "#kontor/catering", "#kontor/catering/uus"
EVENT = re.compile(r"#kontor/catering/[0-9a-f-]{36}$")
OFFER = re.compile(r"#kontor/catering/[0-9a-f-]{36}/pakkumine$")


def at(page, what):
    expect(page).to_have_url(what if isinstance(what, re.Pattern) else re.compile(re.escape(what) + "$"))


def saved_event(page, title="Kase pidu"):
    new_event(page, title, 80)
    dish(page, "Kohv")
    page.click("#catering-draft-save")
    expect(page.locator("#catering-result")).to_contain_text("v1 salvestatud")


@pytest.mark.parametrize("size", [(1366, 768), (390, 844)])
def test_back_goes_one_step_and_a_reload_stays(page, size):
    page.set_viewport_size({"width": size[0], "height": size[1]})
    start(page); at(page, LIST)
    page.click("#catering-draft-new"); at(page, NEW)
    page.go_back(); expect(page.locator("#catering-events")).to_be_visible()
    saved_event(page); at(page, EVENT)                                      # the new event got its number: still one step
    page.click("#catering-offer-open")
    expect(page.locator("#offer-form")).to_be_visible(); at(page, OFFER)
    page.reload()
    expect(page.locator("#offer-form")).to_be_visible(); at(page, OFFER)
    page.go_back()
    expect(page.locator("#catering-title")).to_have_value("Kase pidu"); at(page, EVENT)
    page.reload()
    expect(page.locator("#catering-title")).to_have_value("Kase pidu")
    page.go_back()
    expect(page.locator(".event-row")).to_contain_text("Kase pidu"); at(page, LIST)
    page.go_forward()
    expect(page.locator("#catering-title")).to_have_value("Kase pidu")


def test_back_never_throws_away_what_was_typed(page):
    start(page)
    saved_event(page); page.click("#catering-back")
    page.click("[data-open]")
    expect(page.locator("#catering-guests")).to_have_value("80")
    page.fill("#catering-guests", "91")
    page.go_back()
    expect(page.locator("#catering-kept")).to_be_visible()
    expect(page.locator("#catering-guests")).to_have_value("91"); at(page, EVENT)
    page.click("#catering-start-over")
    expect(page.locator(".event-row")).to_contain_text("80 külalist"); at(page, LIST)
    page.click("[data-open]")
    expect(page.locator("#catering-guests")).to_have_value("80")             # given up means given up


def test_the_button_back_says_where_it_goes(page):
    start(page)
    saved_event(page)
    page.click("#catering-offer-open")
    expect(page.locator("#catering-offer-back")).to_have_text("← Menüü ja hind")
    page.click("#catering-offer-back")
    page.click("#catering-back")
    page.locator(".event-row [data-offer]").click()
    expect(page.locator("#catering-offer-back")).to_have_text("← Sündmused")
    page.click("#catering-offer-back")
    expect(page.locator(".event-row")).to_be_visible(); at(page, LIST)


def test_a_copy_is_a_new_event_and_its_original_stays_a_step_back(page):
    start(page)
    saved_event(page)
    original = page.url
    page.click("#catering-copy"); at(page, NEW)
    page.click("#catering-draft-save")
    expect(page.locator("#catering-result")).to_contain_text("v1 salvestatud"); at(page, EVENT)
    assert page.url != original
    page.go_back()
    expect(page.locator("#catering-title")).to_have_value("Kase pidu")
    assert page.url == original


def test_an_event_saved_after_the_person_left_is_found_by_back(page):
    start(page)
    new_event(page, "Kase pidu", 80)
    dish(page, "Kohv")
    expect(page.locator("#catering-result")).to_contain_text("200,00 €")
    held = []
    page.route("**/catering/drafts", lambda r: held.append(r) if r.request.method == "POST" else r.continue_())
    page.click("#catering-draft-save")
    while not held:
        page.wait_for_timeout(50)
    page.locator("#office-tab-today").click()
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/catering/drafts")):
        held[0].continue_()
    expect(page.locator("#office-tab-catering")).to_be_visible()
    page.wait_for_timeout(200)
    page.go_back()
    expect(page.locator("#catering-title")).to_have_value("Kase pidu"); at(page, EVENT)


def test_a_link_to_nothing_says_so_and_leads_to_the_list(page):
    start(page)
    page.goto(page.srv.base + "/office/#kontor/catering/00000000-0000-4000-8000-000000000000")
    page.reload()
    expect(page.locator("#office-body")).to_contain_text("ei leitud")
    page.get_by_role("button", name="← Sündmused").click()
    expect(page.locator("#catering-events")).to_be_visible(); at(page, LIST)
