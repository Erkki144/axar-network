"""The till's buttons (owner 30.12: "Kuidas käib kassa nuppude tegemine ja nende haldus … lehele võiks rohkem toote nuppe mahtuda"):
the office sees them as they stand in the till, moves and colours them, and the open till takes them over when they are published."""

from __future__ import annotations

import os

import httpx
import pytest
from conftest import HEADERS
from playwright.sync_api import expect
from test_cashier_ui import add, open_drawer

SHOTS = os.environ.get("SHOTS")


def shot(page, name):
    if SHOTS:
        page.screenshot(path=f"{SHOTS}/{name}.png")


def office(browser, server, size=(1366, 768)):
    page = browser.new_page(viewport={"width": size[0], "height": size[1]})
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    page.goto(f"{server.base}/office/#kontor/menu")
    expect(page.locator("#menu-version")).to_contain_text("Mustand 0")
    return page


def till(browser, server, size=(1366, 768)):
    page = browser.new_page(viewport={"width": size[0], "height": size[1]})
    page.goto(server.base)
    open_drawer(page)
    return page


def tile(page, name):
    return page.locator(".menu-tile", has_text=name)


def names(page):
    return page.locator("#product-grid .product:not([hidden]) .product-name").all_text_contents()


def fits(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def place(server):
    return httpx.get(f"{server.base}/api/v1/pricing/outlets", headers=HEADERS).json()[0]["id"]


def put(server, loc, version, layout):
    return httpx.put(f"{server.base}/api/v1/catalog/menu/{loc}", json={"expected_version": version, "layout": layout}, headers=HEADERS)


def test_from_product_groups_to_the_open_till(browser, server):
    t = till(browser, server)
    before = names(t)
    p = office(browser, server)
    p.click("#menu-start")
    expect(p.locator("#menu-version")).to_have_text("Mustand 1 · veel avaldamata")
    p.click("#menu-publish")
    expect(p.locator("#menu-version")).to_contain_text("avaldatud 1")
    expect(t.locator("#menu-revision")).to_contain_text("versioon 1")                       # nothing pressed at the till
    assert names(t) == before                                                              # the start looks as the till did
    p.locator(".menu-tab", has_text="Toit").click()
    tile(p, "Võileib").click()
    p.fill("#menu-label", "Juustuleib")
    p.keyboard.press("Enter")
    p.select_option("#menu-tone", "mint")
    first = p.locator(".menu-tile").first
    while p.locator("#menu-earlier").is_enabled():
        p.click("#menu-earlier")                                                           # presses do not wait for the saves
    expect(first).to_contain_text("Juustuleib")
    expect(p.locator("#menu-version")).not_to_contain_text("salvesta")
    shot(p, "btn-office1366")
    p.click("#menu-publish")
    b = t.locator(".product", has_text="Juustuleib")
    expect(b).to_have_attribute("data-tone", "mint")
    t.locator(".category-btn", has_text="Toit").click()
    assert names(t)[0] == "Juustuleib"
    b.click()
    expect(t.locator("#basket-items .cart-row")).to_have_count(1)
    assert p.errors == []


def test_groups_inside_groups_and_many_goods_at_once(browser, server):
    p = office(browser, server)
    for g in ("Hommik", "Kuumad"):
        p.fill("#menu-group-label", g)
        p.press("#menu-group-label", "Enter")
        expect(p.locator(".menu-tab.active").first).to_have_text(g)
    p.click("#menu-edit-group")
    p.select_option("#menu-parent", label="Hommik")
    p.click("#menu-group-save")
    p.locator(".menu-tabs.sub .menu-tab", has_text="Kuumad").click()
    p.click("#menu-add-products")
    p.fill("#menu-find", "kohv")
    p.click("#menu-pick-all")
    n = p.locator("#menu-picker .cat-check:not([hidden]) input").count()
    assert n >= 4
    p.click("#menu-add-product")
    expect(p.locator(".menu-tile")).to_have_count(n)
    expect(p.locator(".menu-notice")).to_contain_text("Nupp puudub")
    shot(p, "btn-office-sub")
    expect(p.locator("#menu-version")).not_to_contain_text("salvesta")
    p.click("#menu-publish")
    expect(p.locator("#menu-version")).to_contain_text("avaldatud")
    t = till(browser, server)
    assert t.locator("#category-bar .category-btn").all_text_contents() == ["Kõik", "Hommik"]
    expect(t.locator("#subcategory-bar")).to_be_hidden()
    t.locator("#category-bar .category-btn", has_text="Hommik").click()
    t.locator("#subcategory-bar .category-btn", has_text="Kuumad").click()
    assert len(names(t)) == n
    # No button for bread: the search still finds it, and the empty search hides it again.
    assert "Võileib" not in names(t)
    t.fill("#product-search", "võile")
    assert names(t) == ["Võileib"]
    t.locator("#product-grid .product:not([hidden])").click()
    expect(t.locator("#basket-items .cart-row")).to_have_count(1)
    t.fill("#product-search", "")
    assert "Võileib" not in names(t)
    # Deleting is taken back with one press.
    p.click("#menu-edit-group")
    p.click("#menu-group-remove")
    expect(p.locator(".menu-tile")).to_have_count(0)
    p.click("#menu-undo")
    p.locator(".menu-tab", has_text="Hommik").first.click()
    p.locator(".menu-tabs.sub .menu-tab", has_text="Kuumad").click()
    expect(p.locator(".menu-tile")).to_have_count(n)


def test_dragging_and_a_product_no_longer_sold(browser, server):
    p = office(browser, server)
    p.click("#menu-start")
    p.locator(".menu-tab", has_text="Toit").click()
    was = p.locator(".menu-tile span").all_text_contents()
    p.locator(".menu-tile").nth(2).drag_to(p.locator(".menu-tile").nth(0))
    expect(p.locator(".menu-tile span").first).to_have_text(was[2])
    p.locator(".menu-tile").nth(0).drag_to(p.locator(".menu-tab", has_text="Joogid"))
    expect(p.locator(".menu-tab.active").first).to_have_text("Joogid")
    expect(tile(p, was[2])).to_have_count(1)
    expect(p.locator("#menu-version")).not_to_contain_text("salvesta")
    pid = next(x["id"] for x in server.api("/api/v1/products") if x["name"] == was[0])
    card = server.api(f"/api/v1/catalog/products/{pid}")
    assert httpx.put(f"{server.base}/api/v1/catalog/products/{pid}", json={"version": card["version"], "active": False}, headers=HEADERS).status_code == 200
    p.reload()
    expect(p.locator(".menu-notice")).to_contain_text(f"Siin ei müüda: {was[0]}")
    p.locator(".menu-tab", has_text="Kohv").click()
    p.locator(".menu-tile").first.click()
    p.select_option("#menu-tone", "sky")                                                   # the rest of the work is not stopped
    expect(p.locator(".menu-tile").first).to_have_attribute("data-tone", "sky")
    expect(p.locator("#menu-version")).not_to_contain_text("salvesta")
    p.click("#menu-publish")
    expect(p.locator("#menu-studio .state-box, #menu-studio [role=status]").filter(has_text=was[0]).first).to_be_visible()
    p.click("#menu-drop-dead")
    p.click("#menu-publish")
    expect(p.locator("#menu-version")).to_contain_text("avaldatud")


def test_two_people_and_a_broken_line(browser, server):
    p = office(browser, server)
    p.click("#menu-start")
    expect(p.locator("#menu-version")).to_contain_text("Mustand 1")
    p.route("**/api/v1/catalog/menu/*", lambda r: r.abort() if r.request.method == "PUT" else r.continue_())
    p.fill("#menu-group-label", "Hommik")
    p.click("#menu-add-group")
    expect(p.locator("#menu-again")).to_be_visible(timeout=20_000)
    expect(p.locator("#menu-version")).to_contain_text("salvestamata")
    expect(p.locator(".menu-tab", has_text="Hommik")).to_be_visible()                       # the work is not lost
    p.unroute("**/api/v1/catalog/menu/*")
    p.click("#menu-again")
    expect(p.locator("#menu-version")).to_contain_text("Mustand 2")
    loc = place(server)
    d = server.api(f"/api/v1/catalog/menu/{loc}")["draft"]
    assert put(server, loc, d["version"], {**d["layout"], "groups": d["layout"]["groups"] + [{"key": "x", "label": "Teine inimene"}]}).status_code == 200
    p.fill("#menu-group-label", "Lõuna")
    p.click("#menu-add-group")
    p.click("#menu-reload")
    expect(p.locator(".menu-tab", has_text="Teine inimene")).to_be_visible()
    assert "Lõuna" not in str(server.api(f"/api/v1/catalog/menu/{loc}"))                     # and theirs was not written over


@pytest.mark.parametrize("size,least", [((1366, 768), 24), ((1024, 768), 16), ((768, 1024), 18), ((390, 844), 9)])
def test_how_many_buttons_the_till_shows(browser, server, size, least):
    loc, head = place(server), HEADERS
    group = httpx.post(f"{server.base}/api/v1/catalog/groups", json={"name": "Proov"}, headers=head).json()["id"]
    ids = [x["id"] for x in server.api("/api/v1/products")]
    layout = {"groups": [{"key": f"g{i}", "label": f"Rühm {i}"} for i in range(8)],
              "placements": [{"key": f"p{g}-{i}", "group_key": f"g{g}", "product_id": pid, "label": f"Pika nimega toode number {g} {i}"} for g in range(8) for i, pid in enumerate(ids)]}
    assert group and put(server, loc, 0, layout).status_code == 200
    assert httpx.post(f"{server.base}/api/v1/catalog/menu/{loc}/publish", json={"version": 1}, headers=head).status_code == 200
    page = till(browser, server, size)
    page.evaluate("scrollTo(0, 0)")
    seen = """() => { let n = 0; for (const b of document.querySelectorAll('#product-grid .product:not([hidden])')) { const r = b.getBoundingClientRect();
        const at = document.elementFromPoint(r.x + r.width / 2, r.bottom - 3); if (at && b.contains(at)) n++; } return n; }"""
    normal = page.evaluate(seen)
    shot(page, f"btn-till{size[0]}")
    page.click("#tile-size")                                                                # medium → large
    large = page.evaluate(seen)
    page.click("#tile-size")                                                                # large → small
    small = page.evaluate(seen)
    shot(page, f"btn-till-small{size[0]}")
    print(size, large, normal, small)
    assert large <= normal <= small and large < small and normal >= least
    assert page.evaluate("Math.min(...[...document.querySelectorAll('#product-grid .product')].map(b => b.offsetHeight))") >= 48
    fits(page)
    page.reload()
    expect(page.locator("#tile-size")).to_have_attribute("aria-label", "Nuppude suurus: väikesed")                     # this till remembers


def test_a_long_name_breaks_between_syllables_and_stays_one_word(browser, server):
    """"Võicroissan t" stood on the phone (30.12). No piece of a word is cut by the edge of its button, and the name keeps its letters."""
    for width in (360, 390):
        page = browser.new_context(viewport={"width": width, "height": 844}).new_page()
        page.goto(server.base)
        page.wait_for_selector("#product-grid .product")
        cut = page.evaluate("""() => [...document.querySelectorAll('#product-grid .product-name')].flatMap((n) => [...n.childNodes]
            .filter((t) => { if (t.nodeType !== 3) return false; const r = document.createRange(); r.selectNodeContents(t);
                             return new Set([...r.getClientRects()].map((x) => Math.round(x.top))).size > 1; }).map(() => n.textContent))""")
        assert cut == []
        assert page.locator(".product .soft").count() > 0
        ends = [page.locator(q).evaluate("(e) => e.getBoundingClientRect().right") for q in ("#sold-out-mode", "#product-grid")]
        assert ends[0] <= ends[1] + 0.5, ends                                            # the row above ends where the buttons end
        assert "Võicroissant" in page.locator("#product-grid .product-name").all_text_contents()
        assert "\u00ad" not in page.locator("#product-grid").aria_snapshot()
        page.context.close()
