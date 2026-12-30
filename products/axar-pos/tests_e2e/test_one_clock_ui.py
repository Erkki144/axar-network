"""Till and office of a business in another zone: both show its time, not Estonia's and not the computer's."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from playwright.sync_api import expect

from conftest import Server


@pytest.mark.parametrize("size", [(1280, 800), (390, 844)], ids=["screen", "phone"])
def test_till_and_office_show_the_time_of_the_business(browser, tmp_path, size):
    srv = Server(tmp_path, {"AXAR_POS_TIMEZONE": "Asia/Tokyo"})
    try:
        ctx = browser.new_context(viewport={"width": size[0], "height": size[1]}, timezone_id="America/New_York")
        page = ctx.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        def close(text):
            shown = datetime.strptime(text, "%d.%m.%Y %H:%M")
            return abs(shown - datetime.now(ZoneInfo("Asia/Tokyo")).replace(tzinfo=None)) < timedelta(minutes=3)
        page.clock.install(time=datetime.now().astimezone())
        page.goto(f"{srv.base}/one/")
        expect(page.locator("#product-grid .product").first).to_be_visible()
        first = page.locator("#local-clock").text_content()
        assert close(first), first
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.clock.run_for(125_000)                                   # the clock of an open till goes on
        assert page.locator("#local-clock").text_content() != first
        page.clock.resume()

        page.goto(f"{srv.base}/office/")
        note = page.locator("#office-body > .muted").first
        expect(note).to_contain_text("Seis kell")
        said = note.text_content().split("Seis kell ")[1][:5]
        now = datetime.now(ZoneInfo("Asia/Tokyo"))
        assert said in {(now - timedelta(minutes=m)).strftime("%H:%M") for m in range(3)}, said
        assert errors == [], errors
        ctx.close()
    finally:
        srv.stop()


def test_a_count_at_an_hour_that_never_was_is_refused_in_words(browser, server):
    page = browser.new_page()
    page.goto(f"{server.base}/office/")
    page.click('[data-tab="invoices"]')
    page.click('[data-tab="counts"]')
    page.get_by_role("button", name="Loetud varem paberile?").click()
    page.locator("#cnt-when").fill("2026-03-29T03:30")
    page.locator("#cnt-new").click()
    expect(page.locator("#cnt-msg")).to_contain_text("Sel ööl keerati kella")
    expect(page.locator("#cnt-new")).to_be_enabled()
    page.locator("#cnt-when").fill("2026-03-29T04:30")                          # the next hour was there once
    page.locator("#cnt-new").click()
    expect(page.locator("#cnt-new")).to_have_count(0)
    page.close()
