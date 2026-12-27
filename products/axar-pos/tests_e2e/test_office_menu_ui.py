"""Office „Kassamenüü“ is easy to arrange (owner 27.12): order, moves, many products at once, a start from the sales groups."""

from __future__ import annotations

import os

import httpx
from playwright.sync_api import expect

from test_inventory_ui import page  # noqa: F401 - fixture (server with the event worker)
from test_office_sales_ui import MGR


def state(page) -> dict:
    loc = page.locator("#menu-outlet").input_value()
    return httpx.get(f"{page.srv.base}/api/v1/catalog/menu/{loc}", headers=MGR, timeout=10).json()


def tiles(page, group: str) -> list[str]:
    return page.locator(f'[data-menu-group="{group}"] > ul > .menu-tile > span:nth-child(2)').all_inner_texts()


def version(page, n: int):
    expect(page.locator("#menu-version")).to_contain_text(f"Mustand {n}")


def open_menu(page):
    page.goto(f"{page.srv.base}/office/")
    page.click("#office-tab-menu")
    version(page, 0)


def test_a_menu_from_the_sales_groups_is_ordered_with_arrows_and_reaches_the_till(page):
    open_menu(page)
    page.click("#menu-from-groups")
    version(page, 1)
    draft = state(page)
    sold = {p["id"]: p for p in draft["products"] if p["variant_of_id"] is None}
    assert sorted(p["product_id"] for p in draft["draft"]["layout"]["placements"]) == sorted(sold)
    names = {g["key"]: g["label"] for g in draft["draft"]["layout"]["groups"]}
    assert all(names[p["group_key"]] == sold[p["product_id"]]["category"] for p in draft["draft"]["layout"]["placements"])
    expect(page.locator("#menu-from-groups")).to_have_count(0)
    group = next(k for k in names if len(tiles(page, k)) > 2)
    was = tiles(page, group)
    first = page.locator(f'[data-menu-group="{group}"] > ul > .menu-tile').first
    expect(first.get_by_role("button", name="ettepoole")).to_be_disabled()
    first.get_by_role("button", name="tahapoole").click()
    version(page, 2)
    page.keyboard.press("Enter")                                         # the same button still has the focus
    version(page, 3)
    assert tiles(page, group) == [was[1], was[2], was[0], *was[3:]]
    top = page.locator("#menu-tree > .menu-group > strong")
    groups = top.all_inner_texts()
    page.locator("#menu-tree > .menu-group").nth(1).locator("> .menu-order button").first.click()
    version(page, 4)
    assert top.all_inner_texts() == [groups[1], groups[0], *groups[2:]]
    page.click("#menu-publish")
    expect(page.locator("#menu-version")).to_contain_text("avaldatud 4")
    page.goto(f"{page.srv.base}/one/")
    expect(page.locator("#menu-revision")).to_contain_text("versioon 4")
    page.locator(".category-btn", has_text=groups[1]).first.click()
    if os.environ.get("AXAR_SHOTS"):
        page.screenshot(path=f"{os.environ['AXAR_SHOTS']}/menu-till.png")


def test_many_products_at_once_and_dragging(page):
    open_menu(page)
    for n, name in enumerate(("Hommik", "Õhtu"), 1):
        page.fill("#menu-group-label", name)
        page.click("#menu-add-group")
        version(page, n)
    morning, evening = (g["key"] for g in state(page)["draft"]["layout"]["groups"])
    page.select_option("#menu-placement-group", morning)
    expect(page.locator("#menu-add-many")).to_be_disabled()
    boxes = page.locator("#menu-pick input")
    for i in range(3):
        boxes.nth(i).check()
    page.fill("#menu-find", "ei ole sellist")
    expect(page.locator("#menu-pick")).to_contain_text("Ei leitud")
    page.fill("#menu-find", "")                                          # what was ticked stays ticked
    expect(page.locator("#menu-add-many")).to_have_text("Lisa valitud (3)")
    page.click("#menu-add-many")
    version(page, 3)
    a, b, c = tiles(page, morning)
    row = lambda text: page.locator(".menu-tile", has=page.locator("span:nth-child(2)", has_text=text)).first      # noqa: E731
    row(c).drag_to(row(a))
    version(page, 4)
    assert tiles(page, morning) == [c, a, b]
    row(a).drag_to(page.locator(f'[data-menu-group="{evening}"] > strong'))
    version(page, 5)
    assert (tiles(page, morning), tiles(page, evening)) == ([c, b], [a])
    page.locator(f'[data-menu-group="{evening}"] > strong').drag_to(page.locator(f'[data-menu-group="{morning}"] > strong'))
    version(page, 6)
    assert page.locator("#menu-tree > .menu-group > strong").all_inner_texts() == ["Õhtu", "Hommik"]
    for width in (390, 1280):
        page.set_viewport_size({"width": width, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        if os.environ.get("AXAR_SHOTS"):
            page.screenshot(path=f"{os.environ['AXAR_SHOTS']}/menu-{width}.png", full_page=True)


def test_a_product_stands_once_in_a_group_also_when_dragged(page):
    open_menu(page)
    for n, name in enumerate(("Hommik", "Õhtu"), 1):
        page.fill("#menu-group-label", name)
        page.click("#menu-add-group")
        version(page, n)
    morning, evening = (g["key"] for g in state(page)["draft"]["layout"]["groups"])
    for n, group in enumerate((morning, evening), 3):
        page.select_option("#menu-placement-group", group)
        page.locator("#menu-pick input").first.check()
        page.click("#menu-add-many")
        version(page, n)
    page.locator(f'[data-menu-group="{morning}"] .menu-tile').drag_to(page.locator(f'[data-menu-group="{evening}"] > strong'))
    page.wait_for_timeout(300)
    version(page, 4)                                                     # nothing was saved
    assert len(tiles(page, morning)) == len(tiles(page, evening)) == 1


def test_small_things_of_the_menu(page):
    """What was wrong when it was used by hand (27.12): the chosen group jumped back, two presses made two forms."""
    open_menu(page)
    page.fill("#menu-group-label", "Hommik")
    page.keyboard.press("Enter")
    version(page, 1)
    expect(page.locator("#menu-group-label")).to_be_focused()            # the next name can be typed at once
    page.keyboard.type("Õhtu")
    page.keyboard.press("Enter")
    version(page, 2)
    evening = state(page)["draft"]["layout"]["groups"][1]["key"]
    expect(page.locator("#menu-placement-group")).to_have_value(evening)  # products go to the group just made
    for n in (3, 4):
        page.locator("#menu-pick input").first.check()
        page.click("#menu-add-many")
        version(page, n)
        expect(page.locator("#menu-placement-group")).to_have_value(evening)
    assert len(tiles(page, evening)) == 2
    first = page.locator(f'[data-menu-group="{evening}"] .menu-tile').first
    first.get_by_role("button", name="Muuda nimetust").click()
    expect(first.locator("input")).to_have_count(1)
    first.get_by_role("button", name="Muuda nimetust").click()           # pressed again it closes
    expect(first.locator("input")).to_have_count(0)
    first.get_by_role("button", name="Muuda nimetust").click()
    page.keyboard.type("Uus nimi")                                       # the old one is selected
    page.keyboard.press("Enter")
    version(page, 5)
    assert tiles(page, evening)[0] == "Uus nimi"
    first.get_by_role("button", name="Eemalda nupp").click()
    version(page, 6)
    page.click("#menu-publish")
    expect(page.locator("#menu-version")).to_contain_text("kassas on see menüü")
    expect(page.locator("#menu-undo")).to_be_disabled()
    page.locator(".menu-tile").first.get_by_role("button", name="Eemalda nupp").click()
    version(page, 7)
    expect(page.locator("#menu-version")).to_contain_text("muudatused on avaldamata")
    page.click("#menu-undo")
    version(page, 8)
    assert len(tiles(page, evening)) == 1
    expect(page.locator("#menu-version")).to_contain_text("kassas on see menüü")     # the same as published again
