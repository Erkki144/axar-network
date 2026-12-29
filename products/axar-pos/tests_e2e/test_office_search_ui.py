"""The office's search box: a few letters and Enter lead to the view, the product, the goods or the invoice."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from test_inventory_ui import page  # noqa: F401 - fixture (server with the event worker)
from test_office_sales_ui import sold
from test_stock_forms_ui import add_goods


def start(page):
    page.goto(f"{page.srv.base}/office/")
    expect(page.locator("#office-search")).to_be_visible()


def hit(page, part, text):
    return page.locator(".search-part", has=page.get_by_role("heading", name=part, exact=True)).locator(".search-hit", has_text=text)


def test_a_view_is_found_by_its_name_and_by_what_is_done_there(page):
    start(page)
    page.keyboard.press("Control+k")
    expect(page.locator("#office-search")).to_be_focused()
    page.keyboard.type("omahind")                                        # nobody wrote "Retseptid"
    expect(hit(page, "Vaated", "Retseptid")).to_be_visible()
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    expect(page.locator('[data-tab="recipes"]')).to_have_attribute("aria-current", "page")
    expect(page.locator("#office-search")).to_have_value("")
    expect(page.locator("#office-search-hits")).to_be_hidden()
    page.fill("#office-search", "köögid")
    hit(page, "Vaated", "Köögid").click()
    expect(page.locator("#office-tab-kitchens")).to_have_attribute("aria-current", "page")
    # Generic cost lookup stays on recipe costing, while event work is discoverable.
    for term in ("sündmus", "kalkulatsioon", "menüümeister", "Sündmused ja kalkulatsioonid"):
        page.fill("#office-search", term)
        expect(hit(page, "Vaated", "Sündmused ja kalkulatsioonid")).to_be_visible()
        hit(page, "Vaated", "Sündmused ja kalkulatsioonid").click()
        expect(page.locator("#office-tab-catering")).to_have_attribute("aria-current", "page")


def test_a_product_goods_a_till_and_an_invoice_open_where_they_are(page):
    srv = page.srv
    sold(srv)
    product, till = srv.api("/api/v1/products")[0], srv.api("/api/v1/registers")[0]
    start(page)
    page.click('[data-tab="invoices"]')
    add_goods(page, "Jahu", "Kartul")
    page.fill("#office-search", product["name"])
    hit(page, "Tooted", product["name"]).first.click()
    expect(page.locator("#office-tab-catalog")).to_have_attribute("aria-current", "page")
    expect(page.locator("#card-name")).to_have_value(product["name"])
    page.fill("#office-search", "kartul")
    hit(page, "Laokaubad", "Kartul").click()
    expect(page.locator("tr[data-item]")).to_have_count(1)
    expect(page.locator("tr[data-item]")).to_contain_text("Kartul")
    page.fill("#office-search", till["code"])
    hit(page, "Müügikohad ja kassad", till["name"]).first.click()
    expect(page.locator(f'[data-register="{till["code"]}"]')).to_be_focused()
    page.fill("#office-search", "1")
    expect(page.locator("#office-search-hits")).to_be_hidden()               # one sign is not a question yet
    page.fill("#office-search", "#1")
    hit(page, "Müügiarved", "#1").click()
    expect(page.locator("#invoices-search")).to_have_value("1")
    expect(page.locator("#office-tab-invoices")).to_have_attribute("aria-current", "page")


def test_only_the_last_question_is_answered_and_a_lost_one_is_said(page):
    start(page)
    held = []
    page.route(re.compile(r"/admin/search\?q=ko$"), lambda r: held.append(r))
    page.fill("#office-search", "ko")
    page.wait_for_timeout(500)
    assert held
    page.fill("#office-search", "xyzxyz")
    expect(page.locator("#office-search-hits")).to_contain_text("ei leitud midagi")
    held[0].continue_()
    page.wait_for_timeout(300)
    expect(page.locator("#office-search-hits")).to_contain_text("ei leitud midagi")
    page.route(re.compile(r"/admin/search\?q=laud"), lambda r: r.abort())
    page.fill("#office-search", "laud")
    expect(page.locator("#office-search-hits [role=alert]")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("#office-search-hits")).to_be_hidden()
    expect(page.locator("#office-search")).to_have_value("")


@pytest.mark.parametrize("width", [390, 1280])
def test_the_answers_fit_the_screen(page, width):
    page.set_viewport_size({"width": width, "height": 844})
    start(page)
    page.fill("#office-search", "ka")
    expect(page.locator(".search-hit").first).to_be_visible()
    box = page.locator("#office-search-hits").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= width
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert min(b.bounding_box()["height"] for b in page.locator(".search-hit").all()) >= 44
    import os
    if os.environ.get("AXAR_SHOTS"):
        page.screenshot(path=f"{os.environ['AXAR_SHOTS']}/search-{width}.png")


def test_personnel_is_a_distinct_domain_and_workflows_are_searchable(page):
    start(page)
    expect(page.locator(".menu-group strong")).to_have_text(
        ["Müük ja finantsid", "Tooted ja retseptid", "Ladu", "Personal", "Müügikohad ja seadmed", "Süsteem ja seadistused"]
    )
    for term, label, tab in [
        ("graafik", "Meeskond ja graafikud", "team-board"),
        ("päevatulemus", "Tööaeg ja töötasu", "people-costs"),
        ("müügiarve", "Müügiarved", "invoices"),
        ("kassavahetus", "Kassavahetused", "shifts"),
    ]:
        page.fill("#office-search", term)
        page.locator(".search-hit").filter(has=page.get_by_text(label,exact=True).and_(page.locator("strong"))).click()
        expect(page.locator("#office-tab-" + tab)).to_have_attribute("aria-current", "page")
    page.fill("#office-search", "ostuarve")
    hit(page, "Vaated", "Ostuarved").click()
    expect(page.locator('[data-tab="invoices"]')).to_have_attribute("aria-current", "page")
    expect(page.locator('[data-tab="invoices"]')).to_have_text("Ostuarved")
