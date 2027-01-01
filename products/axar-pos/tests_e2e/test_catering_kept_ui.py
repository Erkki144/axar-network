"""What is being written in catering waits while the person looks at another view, with the connection it had."""
import pytest
from playwright.sync_api import expect
from test_catering_whole_job_ui import dish, new_event, start
from test_inventory_ui import page  # noqa:F401

KEPT = "pooleli töö on alles"


def away(page):
    page.locator("#office-tab-today").click()
    expect(page.locator("#today-figures")).to_be_visible()
    expect(page.locator("#office-tab-catering")).to_contain_text("pooleli")


def back(page):
    page.locator("#office-tab-catering").click()


def test_an_event_and_its_offer_wait_while_another_view_is_open(page):
    start(page)
    new_event(page, "Kase pidu", 80)
    dish(page, "Kohv")
    away(page)
    back(page)
    expect(page.locator("#catering-kept")).to_contain_text(KEPT)
    expect(page.locator("#catering-title")).to_have_value("Kase pidu")
    page.fill("#catering-guests", "90")                                              # it still works, not only looks the same
    expect(page.locator("#catering-result")).to_contain_text("225,00 €")
    page.click("#catering-offer-open")
    page.wait_for_selector("#offer-form")
    expect(page.locator("#catering-kept")).to_have_count(0)                          # saved: nothing waits
    page.fill("#offer-client-name", "Näidis OÜ")
    page.fill("#offer-client-phone", "555 0101")
    away(page)
    back(page)
    expect(page.locator("#catering-kept")).to_contain_text(KEPT)
    expect(page.locator("#offer-client-phone")).to_have_value("555 0101")
    page.click("#offer-save")
    expect(page.locator("#offer-sheet")).to_contain_text("555 0101")
    expect(page.locator("#catering-kept")).to_have_count(0)
    page.locator("#office-tab-today").click()
    back(page)
    expect(page.locator("#catering-events")).to_contain_text("Kase pidu")            # nothing unsaved: the list


@pytest.mark.parametrize("answer", ["saved", "lost"])
def test_a_save_on_its_way_while_the_person_leaves_is_neither_lost_nor_made_twice(page, answer):
    start(page)
    new_event(page, "Kase pidu", 80)
    dish(page, "Kohv")
    expect(page.locator("#catering-result")).to_contain_text("200,00 €")
    held = []
    page.route("**/catering/drafts", lambda r: held.append(r) if r.request.method == "POST" else r.continue_())
    page.click("#catering-draft-save")
    while not held:
        page.wait_for_timeout(50)
    away(page)
    if answer == "saved":
        with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/catering/drafts")):
            held[0].continue_()
        page.wait_for_timeout(200)
        back(page)
    else:
        held[0].fetch()                                                              # the server saved it, the answer never came
        held[0].abort()
        page.wait_for_timeout(200)
        page.unroute("**/catering/drafts")
        back(page)
        expect(page.locator("#catering-msg")).to_contain_text("vastus jäi saamata")
        page.click("#catering-draft-save")
        expect(page.locator("#catering-result")).to_contain_text("v1 salvestatud")
        page.click("#catering-back")
    expect(page.locator("[data-draft]")).to_have_count(1)


def test_giving_up_is_one_plain_choice(page):
    start(page)
    new_event(page, "Kase pidu", 80)
    away(page)
    back(page)
    page.click("#catering-start-over")
    expect(page.locator("#catering-events")).to_contain_text("Tulevasi sündmusi ei ole")
    page.locator("#office-tab-today").click()
    expect(page.locator("#office-tab-catering")).not_to_contain_text("pooleli")
