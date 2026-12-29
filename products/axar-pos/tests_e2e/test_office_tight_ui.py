"""The office on a computer stands close together (owner 28.12): one line for the header, the whole menu in sight,
rows that belong together side by side. A finger on a screen just as wide keeps its big buttons."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_stock_forms_ui import add_goods, tab


@pytest.mark.parametrize("area", ["Müük ja finantsid", "Tooted ja retseptid", "Ladu", "Personal", "Müügikohad ja seadmed", "Süsteem ja seadistused"])
def test_the_header_is_one_line_and_the_whole_menu_is_in_sight(page, area):  # noqa: F811
    p = page
    p.set_viewport_size({"width": 1280, "height": 800})
    open_inventory(p)
    menu = p.locator("#office-menu")
    group = menu.locator(f'[data-group="{area}"]')
    if group.get_attribute("aria-expanded") == "false":
        group.click()
    expect(menu.locator(".menu-views:visible")).to_have_count(1)          # one group at a time: the others stay in sight
    expect(menu).to_be_visible()
    head = p.locator(".office-bar").bounding_box()
    assert head["height"] <= 64
    last = menu.locator("button:visible").last.bounding_box()
    assert last["y"] + last["height"] <= 800
    body = p.locator(".office-main > section").bounding_box()
    assert menu.bounding_box()["x"] + menu.bounding_box()["width"] <= body["x"]


def test_every_stock_view_stands_in_the_menu_once(page):  # noqa: F811
    open_inventory(page)
    names = page.evaluate("""async () => { const m = await import('./inventory.mjs');
        return m.INVENTORY_TABS.map((t) => t[0]); }""")
    assert len(set(names)) == len(names) == 10
    expect(page.locator("#office-menu [data-tab]")).to_have_count(len(names))


def test_a_short_form_is_filled_from_left_to_right(page):  # noqa: F811
    p = page
    p.set_viewport_size({"width": 1280, "height": 800})
    open_inventory(p)
    tab(p, "writeoffs")
    boxes = [p.locator(x).bounding_box() for x in ("#wo-wh", "#wo-item", "#wo-qty", "#wo-reason", "#wo-note", "#wo-save")]
    ends = [round(b["y"] + b["height"]) for b in boxes]
    assert max(ends) - min(ends) <= 2, ends                              # one line, the button at its end
    assert [b["x"] for b in boxes] == sorted(b["x"] for b in boxes)


@pytest.mark.parametrize("view,at", [("writeoffs", "wo"), ("transfers", "tr")])
def test_the_typed_quantity_is_in_sight(page, view, at):  # noqa: F811
    """„= 1000 g“ beside the quantity left its field 26 px wide: the number was not seen (and with the letters of CI the
    words broke on two lines and pushed the field 2 px out of its line)."""
    p = page
    p.set_viewport_size({"width": 1280, "height": 800})
    open_inventory(p)
    add_goods(p, "Jahu")
    tab(p, "warehouses")
    p.fill("#wh-name", "Baar")
    p.press("#wh-name", "Enter")
    expect(p.locator("#inv-body")).to_contain_text("Ladu Baar lisatud.")
    tab(p, view)
    goods = p.locator(f"#{at}-item")
    goods.select_option(goods.locator("option", has_text="Jahu").get_attribute("value"))
    p.fill(f"#{at}-qty", "1234,5")
    expect(p.locator(".unit-echo")).to_contain_text("= ")
    qty, echo, unit = (p.locator(x).bounding_box() for x in (f"#{at}-qty", ".unit-echo", f"#{at}-unit"))
    assert p.locator(f"#{at}-qty").evaluate("x => x.clientWidth") >= 60      # the browser counts a field without its padding
    assert abs(qty["y"] - p.locator(f"#{at}-item").bounding_box()["y"]) < 1 and abs(qty["y"] - unit["y"]) < 1
    assert echo["y"] >= qty["y"] + qty["height"]
    below = [b.bounding_box() for b in p.locator(".transfer-form > *").all() if b.is_visible()]
    form = p.locator(".transfer-form").bounding_box()
    assert echo["y"] + echo["height"] <= form["y"] + form["height"]
    for b in below:                                                      # and it lies over nothing
        apart = b["y"] >= echo["y"] + echo["height"] - 1 or b["y"] + b["height"] <= echo["y"] + 1
        assert apart or b["x"] >= echo["x"] + echo["width"] or b["x"] + b["width"] <= echo["x"], (b, echo)


def test_a_finger_on_a_wide_screen_keeps_big_buttons(browser, page):  # noqa: F811
    ctx = browser.new_context(viewport={"width": 1280, "height": 800}, has_touch=True, is_mobile=True)
    t = ctx.new_page()
    t.goto(page.srv.base + "/office/")
    t.locator('[data-group="Ladu"]').tap()
    t.locator('[data-tab="writeoffs"]').tap()
    expect(t.locator("#wo-save")).to_be_visible()
    for x in ("#wo-wh", "#wo-qty", "#wo-save", '[data-tab="stock"]'):
        assert t.locator(x).bounding_box()["height"] >= 48, x
    ctx.close()
