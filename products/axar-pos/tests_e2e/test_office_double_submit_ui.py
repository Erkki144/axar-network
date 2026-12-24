"""UX gate step 4 (#60, owner 15.12): office forms under a slow server - double tap.

The office runs on an ordinary PC browser. When the server answers slowly, a manager
taps "Lisa" again. Before this slice each tap sent its own POST: two kitchens, two
product groups, two price lists, two price proposals for the same product - or a
"code already exists" error right after the first tap had succeeded.

Each test holds the first write request (the server is slow), taps the button three
times, then lets it through. Expected: exactly one request reaches the server, the
server holds exactly one new record, the button shows it is working while the request
is open, and after an error the same button works again (a retry is possible).
"""

from __future__ import annotations

import httpx
from playwright.sync_api import Page, expect

from test_office_admin import MANAGER, office, open_office  # noqa: F401  (fixture)


def get(srv, path):
    r = httpx.get(f"{srv.base}{path}", headers=MANAGER, timeout=5)
    assert r.status_code == 200, r.text
    return r.json()


def hold_writes(page: Page, pattern: str, method: str = "POST"):
    """Hold matching write requests until release() - the server is slow to answer."""
    state = {"open": False, "held": [], "seen": 0}

    def handler(route):
        if route.request.method != method:
            route.continue_()
            return
        state["seen"] += 1
        if state["open"]:
            route.continue_()
        else:
            state["held"].append(route)

    page.route(pattern, handler)

    def release():
        state["open"] = True
        for r in state["held"]:
            r.continue_()
        state["held"].clear()

    return state, release


def triple_tap(page: Page, selector: str):
    btn = page.locator(selector)
    btn.click()
    expect(btn).to_have_attribute("aria-busy", "true")      # visible "working" state
    for _ in range(2):
        btn.click(force=True)                                 # a real finger does not wait for enabled


def test_kitchen_add_twice_on_a_slow_server_creates_one_kitchen(office):  # noqa: F811
    p, srv = office, office.srv
    before = len(get(srv, "/api/v1/admin/kitchens")["kitchens"])
    open_office(p)
    p.click("#office-tab-kitchens")
    box = p.locator(".kitchen-place").first
    box.locator(".kitchen-create summary").click()
    box.locator(".kitchen-new-name").fill("Grill")
    state, release = hold_writes(p, "**/api/v1/admin/kitchens")
    triple_tap(p, ".kitchen-place >> nth=0 >> .kitchen-add")
    p.wait_for_timeout(300)
    assert state["seen"] == 1, f"{state['seen']} POSTs for one kitchen"
    release()
    expect(p.locator("#office-body")).to_contain_text("Grill")
    p.wait_for_timeout(300)
    names = [k["name"] for k in get(srv, "/api/v1/admin/kitchens")["kitchens"]]
    assert len(names) == before + 1 and names.count("Grill") == 1, names


def test_group_and_price_list_add_twice_create_one_each(office):  # noqa: F811
    p, srv = office, office.srv
    open_office(p)
    p.click("#office-tab-catalog")
    p.fill("#group-name", "Jäätised")
    state, release = hold_writes(p, "**/api/v1/catalog/groups")
    triple_tap(p, "#group-submit")
    p.wait_for_timeout(300)
    assert state["seen"] == 1, f"{state['seen']} POSTs for one group"
    release()
    expect(p.locator("#cat-groups")).to_contain_text("Jäätised")
    groups = [g["name"] for g in get(srv, "/api/v1/catalog/groups")]
    assert groups.count("Jäätised") == 1, groups

    p.fill("#list-name", "Suvehinnad")
    state, release = hold_writes(p, "**/api/v1/pricing/lists")
    triple_tap(p, "#list-submit")
    p.wait_for_timeout(300)
    assert state["seen"] == 1, f"{state['seen']} POSTs for one price list"
    release()
    expect(p.locator("#list-name")).to_have_value("")
    p.wait_for_timeout(300)
    lists = [x["name"] for x in get(srv, "/api/v1/pricing/lists")]
    assert lists.count("Suvehinnad") == 1, lists


def test_new_product_twice_creates_one_product_and_no_false_error(office):  # noqa: F811
    p, srv = office, office.srv
    open_office(p)
    p.click("#office-tab-catalog")
    p.fill("#new-sku", "DBL-1")
    p.fill("#new-name", "Topeltproov")
    p.fill("#new-price", "3,50")
    state, release = hold_writes(p, "**/api/v1/catalog/products")
    triple_tap(p, "#new-submit")
    p.wait_for_timeout(300)
    assert state["seen"] == 1, f"{state['seen']} POSTs for one product"
    release()
    expect(p.locator("#new-msg")).to_contain_text("Toode DBL-1 lisati")
    expect(p.locator("#new-msg")).not_to_contain_text("juba")
    skus = [x["sku"] for x in get(srv, "/api/v1/catalog/products?include_inactive=true&q=DBL-1")]
    assert skus.count("DBL-1") == 1, skus


def test_button_works_again_after_a_failed_request(office):  # noqa: F811
    """A lost answer must not leave the button locked: the manager can retry."""
    p, srv = office, office.srv
    open_office(p)
    p.click("#office-tab-catalog")
    p.fill("#group-name", "Kordus")
    fail = {"n": 0}

    def drop_once(route):
        if route.request.method == "POST" and fail["n"] == 0:
            fail["n"] += 1
            route.abort("connectionreset")
        else:
            route.continue_()

    p.route("**/api/v1/catalog/groups", drop_once)
    p.click("#group-submit")
    expect(p.locator("#cat-groups [role=alert], #cat-groups .error")).to_be_visible()
    btn = p.locator("#group-submit")
    expect(btn).not_to_have_attribute("aria-busy", "true")
    expect(btn).to_be_enabled()
    btn.click()
    expect(p.locator("#cat-groups")).to_contain_text("Kordus")
    groups = [g["name"] for g in get(srv, "/api/v1/catalog/groups")]
    assert groups.count("Kordus") == 1, groups
