"""The menu of the till (owner 28.12): products stand in their groups, in the order of the office, and all are in sight."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from conftest import Server
from test_cashier_ui import open_drawer
from test_stocktake_ui import call

SEEN = """() => [...document.querySelectorAll('#product-grid > *')].filter((x) => x.getClientRects().length)
    .map((x) => x.matches('.menu-group') ? `[${x.textContent}]` : x.querySelector('.product-name').textContent)"""


@pytest.fixture()
def srv(tmp_path):
    s = Server(tmp_path)
    yield s
    s.stop()


@pytest.mark.parametrize("w,h", [(1280, 800), (1024, 768), (390, 844)])
def test_the_menu_stands_in_the_groups_and_the_order_of_the_office(browser, srv, w, h):
    groups = {}
    for name, sort in (("Supid", 1), ("Alkohol", 2)):              # not in the order of the alphabet
        groups[name] = call(srv, "POST", "/api/v1/catalog/groups", {"name": name, "parent_id": None, "sort": sort})["id"]
    known = {p["name"]: p for p in call(srv, "GET", "/api/v1/catalog/products")}
    for product, group in (("Päevasupp", "Supid"), ("Õunamahl", "Alkohol")):
        call(srv, "PUT", f"/api/v1/catalog/products/{known[product]['id']}", {"group_id": groups[group], "version": known[product]["version"]})
    p = browser.new_context(viewport={"width": w, "height": h}).new_page()
    p.goto(f"{srv.base}/one/")
    p.wait_for_selector("#product-grid .product")
    if p.locator("#open-drawer").is_visible():
        open_drawer(p)
    seen = p.evaluate(SEEN)
    assert seen[:4] == ["[Supid]", "Päevasupp", "[Alkohol]", "Õunamahl"], seen
    assert [x for x in seen if x[0] == "["][-1] == "[Muud]"
    for i, x in enumerate(seen):                                    # by name inside a group
        if x[0] != "[" and seen[i - 1][0] != "[":
            assert p.evaluate("([a, b]) => a.localeCompare(b, 'et') < 0", [seen[i - 1], x]), seen
    assert p.locator(".category-btn").all_inner_texts()[:3] == ["Kõik", "Supid", "Alkohol"]
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    p.fill("#product-search", "latte")                              # a heading without products is not left standing
    assert p.evaluate(SEEN) == ["[Kohv]", "Latte"]
    p.fill("#product-search", "")
    p.locator(".category-btn", has_text="Supid").click()            # one group chosen: its name is on the button
    assert p.evaluate(SEEN) == ["Päevasupp"]
    p.locator("#product-grid .product:visible").click()
    expect(p.locator("#basket-count")).to_have_text("1")


@pytest.mark.parametrize("w,h", [(1280, 800), (1366, 768)])
def test_twelve_products_in_four_groups_are_in_sight_at_once(browser, srv, w, h):
    p = browser.new_context(viewport={"width": w, "height": h}).new_page()
    p.goto(f"{srv.base}/one/")
    p.wait_for_selector("#product-grid .product")
    if p.locator("#open-drawer").is_visible():
        open_drawer(p)
    assert p.locator("#product-grid .product").count() == 12
    last = p.locator("#product-grid .product").last.bounding_box()
    assert last["y"] + last["height"] <= h


@pytest.mark.parametrize("w,h", [(1280, 800), (390, 844)])
def test_every_view_of_the_till_is_tidy(browser, srv, w, h):
    """Found on pictures 28.12: a day as 2026-12-28, amounts broken in the middle, buttons that touch."""
    p = browser.new_context(viewport={"width": w, "height": h}).new_page()
    p.goto(f"{srv.base}/one/")
    p.wait_for_selector("#product-grid .product")
    if p.locator("#open-drawer").is_visible():
        open_drawer(p)
    p.locator('#product-grid button[aria-label^="Lisa ostukorvi: Kohv,"]').click()
    p.locator("#pay-button:visible, #mini-cart button:visible", has_text="Sularaha").first.click()
    amounts = p.locator(".quick-amounts button")
    expect(amounts.first).to_be_visible()
    assert amounts.evaluate_all("x => x.filter((b) => b.scrollWidth > b.clientWidth).length") == 0
    assert max(amounts.evaluate_all("x => x.map((b) => b.getBoundingClientRect().height)")) <= 50      # one line each
    p.locator("#modal .primary-btn:visible").last.click()
    expect(p.locator("#dialog-title")).to_have_text("Makse kinnitatud")
    p.keyboard.press("Escape")
    for view, there in (("tables", "#table-grid"), ("kitchen", ".ticket-ready"), ("pickup", "#view-root > *"), ("manager", "#report .stat >> nth=3")):
        p.click(f"[data-mode={view}]")
        expect(p.locator(there).first).to_be_visible()
        assert p.evaluate("document.body.innerText.match(/\\b\\d{4}-\\d{2}-\\d{2}\\b/g)") is None, view
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth"), view
        if view == "tables":
            assert p.locator("#product-module").bounding_box()["y"] - (lambda b: b["y"] + b["height"])(p.locator("#table-grid").bounding_box()) >= 12
        if view == "kitchen":
            # Both in one step: the remembered tickets stand first, and the server's answer draws them anew in between.
            gap = p.evaluate("""() => document.querySelector('.ticket-ready').getBoundingClientRect().top
                - document.querySelector('.ticket-start').getBoundingClientRect().bottom""")
            assert gap >= 8
