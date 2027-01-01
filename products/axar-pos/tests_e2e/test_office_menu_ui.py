"""One menu for the whole office (#415, owner 30.12): groups by what a person came to do, at the side on a computer, over the
page on a phone. Opening a group loses nothing, and what is not finished is said beside its name."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_stock_forms_ui import tab

GROUPS = ["Müük ja finantsid", "Tooted ja retseptid", "Ladu", "Personal", "Müügikohad ja seadmed", "Süsteem ja seadistused"]


def start(p, width, height):
    p.set_viewport_size({"width": width, "height": height})
    p.goto(p.srv.base + "/office/")
    p.wait_for_selector("#today-figures")


def no_sideways(p):
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")


@pytest.mark.parametrize("width,height", [(1100, 768), (1366, 768), (1920, 1080)])
def test_at_the_side_of_a_computer(page, width, height):  # noqa: F811
    p = page
    start(p, width, height)
    menu, body = p.locator("#office-menu"), p.locator("#office-body")
    expect(p.locator("#office-menu-open")).to_be_hidden()
    expect(menu.locator(".menu-row:visible strong")).to_have_text(["Ülevaade", "AI-assistent", GROUPS[0], "Catering", *GROUPS[1:]])
    m, b = menu.bounding_box(), body.bounding_box()
    assert m["x"] + m["width"] <= b["x"]
    where = p.url
    p.click('[data-group="Ladu"]')                                      # only looking: the view stays
    assert p.url == where and body.is_visible()
    p.click('[data-tab="stock"]')
    expect(p.locator('[data-tab="stock"]')).to_have_attribute("aria-current", "page")
    p.click('[data-group="Müügikohad ja seadmed"]')
    expect(menu.locator('[aria-expanded="true"] strong')).to_have_text(["Müügikohad ja seadmed"])
    p.click("#office-tab-places")
    expect(p).to_have_url(re.compile("#kontor/places$"))
    expect(menu.locator("[aria-current]")).to_have_count(1)
    no_sideways(p)


@pytest.mark.parametrize("width,height", [(390, 844), (768, 1024)])
def test_over_the_page_on_a_phone_and_a_tablet(page, width, height):  # noqa: F811
    p = page
    start(p, width, height)
    menu, opener = p.locator("#office-menu"), p.locator("#office-menu-open")
    expect(menu).to_be_hidden()
    expect(opener).to_contain_text("Ülevaade")                         # says where the person is
    opener.click()
    expect(menu.locator('[data-group="Ladu"] small')).to_contain_text("Laoseis · Inventuur · Ostuarved")
    p.click('[data-group="Ladu"]')
    low = [b.bounding_box()["height"] for b in menu.locator("button:visible").all()]
    assert min(low) >= 48
    no_sideways(p)
    p.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(opener).to_be_focused()
    opener.click()
    p.click('[data-group="Ladu"]')
    p.locator('[data-tab="counts"]').click()
    expect(menu).to_be_hidden()
    expect(opener).to_contain_text("Inventuur")
    expect(p).to_have_url(re.compile("#ladu/counts$"))
    p.go_back()
    expect(opener).to_contain_text("Ülevaade")
    no_sideways(p)


def test_unfinished_stock_work_is_said_in_the_menu_from_everywhere(page):  # noqa: F811
    p = page
    p.set_viewport_size({"width": 1366, "height": 768})
    open_inventory(p)
    tab(p, "warehouses")
    p.fill("#wh-name", "Baar")
    p.click("#office-tab-today")
    expect(p.locator('[data-group="Ladu"]')).to_contain_text("pooleli")
    p.click('[data-group="Ladu"]')
    expect(p.locator('[data-tab="warehouses"]')).to_contain_text("pooleli")
    expect(p.locator('[data-group="Ladu"]')).not_to_contain_text("pooleli")      # said once
    p.click('[data-tab="warehouses"]')
    expect(p.locator("#wh-name")).to_have_value("Baar")


def test_the_keyboard_keeps_its_place(page):  # noqa: F811
    p = page
    start(p, 1366, 768)
    p.locator('[data-group="Personal"]').focus()
    p.keyboard.press("Enter")
    expect(p.locator('[data-group="Personal"]')).to_be_focused()
    p.keyboard.press("Tab")
    expect(p.locator("#office-tab-staff")).to_be_focused()
    p.keyboard.press("Enter")
    expect(p.locator("#office-tab-staff")).to_have_attribute("aria-current", "page")
    expect(p.locator("#office-tab-staff")).to_be_focused()


def test_a_slow_view_does_not_take_the_place_back(page):  # noqa: F811
    """30.12: the stock answered after the person had gone on; the menu and the address then said they were in the stock."""
    p = page
    start(p, 1366, 768)
    held, free = [], []
    p.route("**/api/v1/inventory/stock", lambda r: r.continue_() if free else held.append(r))
    p.click('[data-tab="stock"]')
    for _ in range(100):
        p.wait_for_timeout(50)
        if held:
            break
    p.click("#office-tab-places")
    expect(p.locator("#office-body")).to_contain_text("Kesklinna kohvik")
    assert held
    free.append(1)
    for r in held:
        r.continue_()
    p.wait_for_timeout(700)
    expect(p).to_have_url(re.compile("#kontor/places$"))
    expect(p.locator("#office-tab-places")).to_have_attribute("aria-current", "page")
