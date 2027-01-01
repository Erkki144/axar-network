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


def test_a_published_menu_stands_in_its_own_groups_and_names(browser, srv):
    """The published menu (its groups, its order, its names) and the headings, colours and „Jääb“ of the grid are one view."""
    ids = {x["name"]: x["id"] for x in call(srv, "GET", "/api/v1/catalog/products")}
    reg = call(srv, "GET", "/api/v1/registers")[0]
    loc = reg["location"]["id"]
    put = [("k1", "hot", "Kohv", "Kohv majale"), ("s1", "food", "Päevasupp", "Tänane supp"), ("k2", "hot", "Latte", "Latte"),
           ("k3", "extra", "Kohv", "Kohv kaasa")]                     # one product twice; the groups take turns in the list
    layout = {"groups": [{"key": "food", "label": "Toit"}, {"key": "hot", "label": "Joogid"},
                         {"key": "extra", "label": "Kaasa", "parent_key": "hot"}],
              "placements": [{"key": k, "group_key": g, "product_id": ids[n], "label": label} for k, g, n, label in put]}
    draft = call(srv, "PUT", f"/api/v1/catalog/menu/{loc}", {"expected_version": 0, "layout": layout})
    call(srv, "POST", f"/api/v1/catalog/menu/{loc}/publish", {"version": draft["version"]})
    p = browser.new_context(viewport={"width": 1280, "height": 800}).new_page()
    p.goto(f"{srv.base}/one/")
    p.wait_for_selector("#product-grid .product")
    if p.locator("#open-drawer").is_visible():
        open_drawer(p)
    whole = ["[Toit]", "Tänane supp", "[Joogid]", "Kohv majale", "Latte", "[Joogid › Kaasa]", "Kohv kaasa"]
    assert p.evaluate(SEEN) == whole
    assert p.locator("#category-bar .category-btn").all_inner_texts() == ["Kõik", "Toit", "Joogid"]
    p.click("#category-bar .category-btn >> text=Joogid")               # a group under it stands on the second row
    under = p.locator("#subcategory-bar .category-btn:visible")
    expect(under.filter(has_text="Kaasa")).to_have_count(1)
    under.filter(has_text="Kaasa").click()
    assert p.evaluate(SEEN)[-1] == "Kohv kaasa" and "Tänane supp" not in p.evaluate(SEEN)
    p.click("#category-bar .category-btn >> text=Kõik")
    assert p.evaluate(SEEN) == whole
    p.fill("#product-search", "kaasa")
    assert p.evaluate(SEEN) == ["[Joogid › Kaasa]", "Kohv kaasa"]
    p.fill("#product-search", "")
    p.locator(".category-btn", has_text="Joogid").first.click()       # with what stands under it
    assert [x for x in p.evaluate(SEEN) if x[0] != "["] == ["Kohv majale", "Latte", "Kohv kaasa"]
    p.locator('[data-placement="k3"]').click()
    expect(p.locator("#basket-count")).to_have_text("1")
    # both tiles of the product say that it is sold out, each under its own name
    call(srv, "PUT", f"/api/v1/registers/{reg['id']}/sold-out", {"product_id": ids["Kohv"], "sold_out": True})
    for key, label in (("k1", "Kohv majale"), ("k3", "Kohv kaasa")):
        expect(p.locator(f'[data-placement="{key}"] .product-price')).to_contain_text("OTSAS")
        assert label in p.locator(f'[data-placement="{key}"]').get_attribute("aria-label")


@pytest.mark.parametrize("w,h", [(1024, 600), (390, 844)], ids=["small till", "phone"])
def test_a_new_menu_reaches_an_open_till_without_taking_what_was_typed(browser, srv, w, h):
    """PRIME 29.12: long names stay readable, an empty group has no heading, a draft changes nothing at the till, and a
    menu published in the middle of the work leaves the search and the basket alone."""
    ids = {x["name"]: x["id"] for x in call(srv, "GET", "/api/v1/catalog/products")}
    loc = call(srv, "GET", "/api/v1/registers")[0]["location"]["id"]
    long_group, long_name = "Hommikusöök ja soojad joogid kaasa ostmiseks", "Kohv kaasa suures korduskasutatavas topsis kaanega"

    def menu(version, supp, publish=True):
        layout = {"groups": [{"key": "hot", "label": long_group}, {"key": "none", "label": "Tühi rühm"}, {"key": "food", "label": "Toit"}],
                  "placements": [{"key": "k1", "group_key": "hot", "product_id": ids["Kohv"], "label": long_name},
                                 {"key": "s1", "group_key": "food", "product_id": ids["Päevasupp"], "label": supp}]}
        out = call(srv, "PUT", f"/api/v1/catalog/menu/{loc}", {"expected_version": version, "layout": layout})
        if publish:
            call(srv, "POST", f"/api/v1/catalog/menu/{loc}/publish", {"version": out["version"]})
        return out["version"]
    first = menu(0, "Tänane supp")
    p = browser.new_context(viewport={"width": w, "height": h}).new_page()
    p.goto(f"{srv.base}/one/")
    p.wait_for_selector("#product-grid .product")
    if p.locator("#open-drawer").is_visible():
        open_drawer(p)
    assert p.evaluate(SEEN) == [f"[{long_group}]", long_name, "[Toit]", "Tänane supp"]
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    cut = p.evaluate("""() => [...document.querySelectorAll('#product-grid .menu-group, #product-grid .product')]
        .filter((x) => x.scrollWidth > x.clientWidth + 1 || x.getBoundingClientRect().right > innerWidth).map((x) => x.textContent)""")
    assert cut == []
    p.locator('[data-placement="k1"]').click()
    expect(p.locator("#basket-count")).to_have_text("1")
    p.fill("#product-search", "supp")
    now = menu(first, "Homne supp", publish=False)
    p.wait_for_timeout(2500)
    assert p.evaluate(SEEN) == ["[Toit]", "Tänane supp"]                                  # only a draft
    call(srv, "POST", f"/api/v1/catalog/menu/{loc}/publish", {"version": now})
    expect(p.locator('[data-placement="s1"] .product-name')).to_have_text("Homne supp", timeout=15_000)
    expect(p.locator("#product-search")).to_have_value("supp")
    expect(p.locator("#basket-count")).to_have_text("1")
