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
    expect(page.locator('[data-tab="recipes"]')).to_have_attribute("aria-selected", "true")
    expect(page.locator("#office-search")).to_have_value("")
    expect(page.locator("#office-search-hits")).to_be_hidden()
    page.fill("#office-search", "köögid")
    hit(page, "Vaated", "Köögid").click()
    expect(page.locator("#office-tab-kitchens")).to_have_attribute("aria-selected", "true")


def test_a_product_goods_a_till_and_an_invoice_open_where_they_are(page):
    srv = page.srv
    sold(srv)
    product, till = srv.api("/api/v1/products")[0], srv.api("/api/v1/registers")[0]
    start(page)
    page.click("#area-inventory")
    add_goods(page, "Jahu", "Kartul")
    page.fill("#office-search", product["name"])
    hit(page, "Tooted", product["name"]).first.click()
    expect(page.locator("#office-tab-catalog")).to_have_attribute("aria-selected", "true")
    expect(page.locator("#card-name")).to_have_value(product["name"])
    page.fill("#office-search", "kartul")
    hit(page, "Laokaubad", "Kartul").click()
    expect(page.locator("tr[data-item]")).to_have_count(1)
    expect(page.locator("tr[data-item]")).to_contain_text("Kartul")
    page.fill("#office-search", till["code"])
    hit(page, "Kohad ja kassad", till["name"]).first.click()
    expect(page.locator(f'[data-register="{till["code"]}"]')).to_be_focused()
    page.fill("#office-search", "1")
    expect(page.locator("#office-search-hits")).to_be_hidden()               # one sign is not a question yet
    page.fill("#office-search", "")                                          # nothing typed: the whole menu, by groups
    expect(page.locator("#office-search-hits")).to_contain_text("Kontroll ja seaded")
    page.fill("#office-search", "#1")
    hit(page, "Arved", "#1").click()
    expect(page.locator("#invoices-search")).to_have_value("1")
    expect(page.locator("#office-tab-invoices")).to_have_attribute("aria-selected", "true")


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
    expect(hit(page, "Kohad ja kassad", "Kassa 1")).to_be_visible()
    box = page.locator("#office-search-hits").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= width
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert min(b.bounding_box()["height"] for b in page.locator(".search-hit").all()) >= 44
    import os
    if os.environ.get("AXAR_SHOTS"):
        page.screenshot(path=f"{os.environ['AXAR_SHOTS']}/search-{width}.png")


def test_enter_opens_the_first_answer_also_when_it_comes_later(page):
    start(page)
    page.fill("#office-search", "köögid")
    page.keyboard.press("Enter")                                         # before the answer is here
    expect(page.locator("#office-tab-kitchens")).to_have_attribute("aria-selected", "true")
    page.click("#office-search")                                         # an empty box shows every view
    expect(page.locator(".search-hit", has_text="Retseptid")).to_be_visible()
    page.fill("#office-search", "seadmed")
    expect(hit(page, "Vaated", "Seadmed")).to_be_visible()
    page.keyboard.press("Enter")
    expect(page.locator("#office-tab-devices")).to_have_attribute("aria-selected", "true")


def test_back_reload_and_a_bookmark_open_the_right_view(page):
    start(page)
    page.click("#office-tab-sales")
    expect(page.locator("#office-tab-sales")).to_be_focused()            # the keyboard goes on from here
    page.keyboard.press("ArrowDown")
    expect(page.locator("#office-tab-invoices")).to_be_focused()
    page.click("#area-inventory")
    page.click('[data-tab="recipes"]')
    page.go_back()
    expect(page.locator('[data-tab="invoices"]')).to_have_attribute("aria-selected", "true")
    page.go_back()
    expect(page.locator("#office-tab-sales")).to_have_attribute("aria-selected", "true")
    page.go_back()
    expect(page.locator("#office-tab-today")).to_have_attribute("aria-selected", "true")
    page.go_forward()
    expect(page.locator("#office-tab-sales")).to_have_attribute("aria-selected", "true")
    page.goto(f"{page.srv.base}/office/#inventory/stock")
    page.reload()
    expect(page.locator('[data-tab="stock"]')).to_have_attribute("aria-selected", "true")
    page.goto(f"{page.srv.base}/office/?x=1#office/nonsense")            # an address nobody knows: the first page
    expect(page.locator("#office-tab-today")).to_have_attribute("aria-selected", "true")
