"""The planned work of an event by stages: the hours give the cost, and stay with the saved version (#415 W2)."""
import re
from datetime import date, timedelta

import pytest
from playwright.sync_api import expect

from test_inventory_ui import page  # noqa: F401
from test_people_shares_ui import shot


def new_event(page):  # noqa: F811
    page.goto(page.srv.base + "/office/#kontor/catering/uus")
    page.fill("#catering-title", "Töö plaan")
    page.fill("#catering-day", (date.today() + timedelta(days=20)).isoformat())
    page.fill("#catering-guests", "100")
    page.fill("#catering-search", "Päevasupp")
    page.locator("#catering-matches button", has_text="Päevasupp").first.click()
    expect(page.locator(".catering-first")).to_be_visible()
    page.click("#catering-costs summary")


def row(page, stage):  # noqa: F811
    return page.locator(f'.catering-work-row[data-stage="{stage}"]')


@pytest.mark.parametrize("w,h", [(1366, 768), (820, 1180), (390, 844)], ids=["laptop", "tablet", "phone"])
def test_hours_by_stage_give_the_cost_of_work(page, w, h):  # noqa: F811
    page.set_viewport_size({"width": w, "height": h})
    new_event(page)
    page.fill("#catering-cost-labour", "500")
    page.click("#catering-work-cooking")
    expect(page.locator("#catering-cost-labour")).to_be_hidden()                    # one source of the cost at a time
    expect(row(page, "cooking").get_by_label("Tunde igaüks")).to_be_focused()
    expect(page.locator("#catering-calc")).to_contain_text("Köök: kirjuta, mitu tundi")
    page.keyboard.type("6")
    row(page, "cooking").get_by_label("Inimesi").fill("2")
    row(page, "cooking").get_by_label("Tunni hind €").fill("14")
    page.click("#catering-work-serving")
    expect(row(page, "serving").get_by_label("Tunni hind €")).to_have_value("14")   # written once
    page.keyboard.type("4:30")
    row(page, "serving").get_by_label("Inimesi").fill("8")
    expect(row(page, "cooking").locator(".catering-sum")).to_have_text(re.compile(r"168,00\s€"))
    expect(row(page, "serving").locator(".catering-sum")).to_have_text(re.compile(r"504,00\s€"))
    expect(page.locator(".catering-work-total")).to_have_text(re.compile(r"Kokku 48 h · tööjõukulu 672,00\s€"))
    page.click("#catering-zero-costs")
    expect(page.locator("#catering-costs summary")).to_have_text(re.compile(r"672,00\s€$"))
    row(page, "serving").scroll_into_view_if_needed()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    boxes = [row(page, "serving").locator("input").nth(n).bounding_box() for n in range(3)]
    assert len({round(b["y"]) for b in boxes}) == 1 and all(b["width"] >= 60 and b["height"] >= 40 for b in boxes)
    shot(page, f"work-plan-{w}")
    with page.expect_response("**/catering/drafts") as saved:
        page.click("#catering-draft-save")
    assert saved.value.status == 201
    expect(page).to_have_url(re.compile(r"#kontor/catering/[0-9a-f-]{36}$"))
    page.reload()                                                                    # the address keeps the event
    expect(page.locator("#catering-title")).to_have_value("Töö plaan")
    page.click("#catering-costs summary")
    expect(row(page, "serving").get_by_label("Tunde igaüks")).to_have_value("4,5")
    expect(row(page, "serving").get_by_label("Inimesi")).to_have_value("8")
    expect(page.locator(".catering-work-total")).to_contain_text("Kokku 48 h")
    expect(page.locator("#catering-cost-labour")).to_be_hidden()


def test_an_unknown_hour_is_not_nothing_and_without_rows_the_typed_sum_counts_again(page):  # noqa: F811
    new_event(page)
    page.fill("#catering-cost-labour", "500")
    page.click("#catering-work-driving")
    page.keyboard.type("3")
    expect(page.locator(".catering-work-total")).to_have_text("Kokku 3 h · mõne etapi tunni hind puudub")
    page.click("#catering-zero-costs")
    expect(page.locator("#catering-costs summary")).to_contain_text("1 teadmata")
    expect(page.locator("#catering-result")).to_contain_text("Veel teadmata: tööjõukulu.")
    page.get_by_role("button", name="Eemalda töö: Vedu").click()
    expect(page.locator("#catering-cost-labour")).to_be_visible()
    expect(page.locator("#catering-cost-labour")).to_have_value("500")
    expect(page.locator("#catering-costs summary")).to_have_text(re.compile(r"500,00\s€$"))
