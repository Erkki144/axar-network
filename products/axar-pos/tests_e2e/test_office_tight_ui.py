"""The office on a computer stands close together (owner 28.12): one line for the header, the whole menu in sight,
rows that belong together side by side. A finger on a screen just as wide keeps its big buttons."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_stock_forms_ui import tab


@pytest.mark.parametrize("area", ["Kontor", "Ladu"])
def test_the_header_is_one_line_and_the_whole_menu_is_in_sight(page, area):  # noqa: F811
    p = page
    p.set_viewport_size({"width": 1280, "height": 800})
    open_inventory(p)
    p.get_by_role("button", name=area, exact=True).click()
    menu = p.locator(".office-tabs")
    expect(menu).to_be_visible()
    head = p.locator(".office-bar").bounding_box()
    assert head["height"] <= 64
    last = menu.locator(".category-btn").last.bounding_box()
    assert last["y"] + last["height"] <= 800
    body = p.locator(".office-page > section").bounding_box()
    assert menu.bounding_box()["x"] + menu.bounding_box()["width"] <= body["x"]


def test_every_stock_view_stands_in_the_menu_once(page):  # noqa: F811
    open_inventory(page)
    names = page.evaluate("""async () => { const m = await import('./inventory.mjs');
        return [m.INVENTORY_TABS.map((t) => t[0]).sort(), m.STOCK_GROUPS.flatMap((g) => g[1]).sort()]; }""")
    assert names[0] == names[1] and len(set(names[0])) == len(names[0])
    expect(page.locator("[data-tab]")).to_have_count(len(names[0]))


def test_a_short_form_is_filled_from_left_to_right(page):  # noqa: F811
    p = page
    p.set_viewport_size({"width": 1280, "height": 800})
    open_inventory(p)
    tab(p, "writeoffs")
    boxes = [p.locator(x).bounding_box() for x in ("#wo-wh", "#wo-item", "#wo-qty", "#wo-reason", "#wo-note", "#wo-save")]
    ends = [round(b["y"] + b["height"]) for b in boxes]
    assert max(ends) - min(ends) <= 2, ends                              # one line, the button at its end
    assert [b["x"] for b in boxes] == sorted(b["x"] for b in boxes)


def test_a_finger_on_a_wide_screen_keeps_big_buttons(browser, page):  # noqa: F811
    ctx = browser.new_context(viewport={"width": 1280, "height": 800}, has_touch=True, is_mobile=True)
    t = ctx.new_page()
    t.goto(page.srv.base + "/office/")
    t.get_by_role("button", name="Ladu", exact=True).tap()
    t.locator('[data-tab="writeoffs"]').tap()
    expect(t.locator("#wo-save")).to_be_visible()
    for x in ("#wo-wh", "#wo-qty", "#wo-save", '[data-tab="stock"]'):
        assert t.locator(x).bounding_box()["height"] >= 48, x
    ctx.close()
