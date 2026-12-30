"""Owner 28.12: moving between warehouses must be simple. Several goods go in one move, all or none."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_allergens_ui import shot
from test_stock_forms_ui import add_goods, invoice, tab


def ready(p):
    open_inventory(p)
    for i, name in enumerate(("Jahu", "Suhkur", "Sool")):
        add_goods(p, name)
        invoice(p, f"A-{i}", name)
    tab(p, "warehouses")
    for name in ("Külmladu", "Baar"):
        p.fill("#wh-name", name)
        p.press("#wh-name", "Enter")
        expect(p.locator("#inv-body")).to_contain_text(f"Ladu {name} lisatud.")
    tab(p, "transfers")
    p.select_option("#tr-to", label="Baar")


def fill(p, name, qty):
    p.select_option("#tr-item", label=f"{name} (kg)")
    p.fill("#tr-qty", qty)


@pytest.mark.parametrize("width,height", [(1280, 800), (390, 844)])
def test_several_goods_go_in_one_move(page, width, height):  # noqa: F811
    p = page
    p.set_viewport_size({"width": width, "height": height})
    ready(p)
    fill(p, "Jahu", "1")
    expect(p.locator("#tr-have")).to_contain_text("Laos ")
    if width > 700:                                                  # the four fields stand on one line
        assert len({round(p.locator(x).bounding_box()["y"]) for x in ("#tr-from", "#tr-to", "#tr-item", "#tr-qty")}) == 1
    p.click("#tr-more")
    expect(p.locator("#tr-item")).to_be_focused()
    fill(p, "Suhkur", "2")
    p.click("#tr-more")
    fill(p, "Jahu", "1")                                             # twice the same: told, nothing lost
    p.click("#tr-more")
    expect(p.locator("#tr-msg")).to_contain_text("Jahu on juba nimekirjas")
    expect(p.locator(".tr-lines tbody tr")).to_have_count(2)

    shot(p, f"filled-{width}")
    fill(p, "Sool", "999")                                           # left in the fields: goes along with the list
    p.click("#tr-save")
    expect(p.locator("#tr-msg")).to_contain_text("Laos pole nii palju: Sool. Midagi ei liigutatud.")
    expect(p.locator(".tr-lines .short")).to_have_count(1)
    expect(p.locator(".inv-transfers")).to_have_count(0)

    shot(p, f"move-{width}")
    p.get_by_role("button", name="Muuda: Sool").click()
    expect(p.locator("#tr-qty")).to_have_value("999")
    p.fill("#tr-qty", "0,5")
    p.get_by_role("button", name="Eemalda: Suhkur").click()
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    posts = []
    p.on("request", lambda r: posts.append(r.url) if r.method == "POST" and r.url.endswith("/transfers") else None)
    p.locator("#tr-save").dblclick()
    expect(p.locator("#inv-body")).to_contain_text("Liigutatud 1 kg Jahu, 0,5 kg Sool")
    expect(p.locator(".inv-transfers tbody tr")).to_have_count(1)
    assert len(posts) == 1


def test_a_slow_answer_and_an_impatient_hand_make_one_move(page):  # noqa: F811
    """The answer takes its time; the person presses again, with the mouse and with Enter. One request, one transfer."""
    p = page
    ready(p)
    posts = []

    def slow(route):
        if route.request.method == "POST":
            posts.append(route)
        else:
            route.continue_()
    p.route("**/api/v1/inventory/transfers", slow)
    fill(p, "Jahu", "1")
    p.click("#tr-more")
    fill(p, "Suhkur", "2")
    p.locator("#tr-save").dblclick()
    p.wait_for_function("document.querySelector('#tr-save').disabled")
    for _ in range(3):
        p.locator("#tr-save").dispatch_event("click")
        p.press("#tr-qty", "Enter")
        p.wait_for_timeout(150)
    assert len(posts) == 1
    posts[0].continue_()
    expect(p.locator("#inv-body")).to_contain_text("Liigutatud 1 kg Jahu, 2 kg Suhkur")
    expect(p.locator(".inv-transfers tbody tr")).to_have_count(1)
    p.wait_for_timeout(300)
    assert len(posts) == 1


def test_a_lost_answer_moves_nothing_twice(page):  # noqa: F811
    p = page
    ready(p)
    lost = []

    def lose(route):
        if route.request.method == "POST" and not lost:
            lost.append(1)
            route.fetch()
            route.abort("connectionreset")
        else:
            route.continue_()
    p.route("**/api/v1/inventory/transfers", lose)
    fill(p, "Jahu", "1")
    p.click("#tr-more")
    fill(p, "Suhkur", "2")
    p.click("#tr-save")
    expect(p.locator("#tr-msg")).not_to_be_empty()
    expect(p.locator(".tr-lines tbody tr")).to_have_count(2)
    p.click("#tr-save")
    expect(p.locator(".inv-transfers tbody tr")).to_have_count(1)
    expect(p.locator("#inv-body")).to_contain_text("Liigutatud 1 kg Jahu, 2 kg Suhkur")


def test_the_list_waits_while_another_view_is_open(page):  # noqa: F811
    p = page
    ready(p)
    fill(p, "Jahu", "1")
    p.click("#tr-more")
    tab(p, "stock")
    tab(p, "transfers")
    expect(p.locator(".tr-lines tbody tr")).to_have_count(1)
