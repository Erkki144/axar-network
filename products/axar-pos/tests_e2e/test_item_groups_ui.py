"""PRODUCT CORE G1 in the browser: the stock item register (Ladu -> Kaubad).

1) Make "Kuivained", then "Jahu" inside it (made in the selected group), then a new item straight
   into "Jahu"; the tree counts it and the table shows its path.
2) The same group name again under the same parent is refused in plain Estonian.
3) Moving: pick an ungrouped item, choose a target, the preview says exactly what changes and
   nothing changes until "Kinnita"; afterwards the path is new and the stock is the same.
4) A group with an item in it cannot be archived; the reason is shown.
"""

from __future__ import annotations

import httpx
from playwright.sync_api import expect

from conftest import HEADERS
from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)


def test_item_register_groups_and_moving(page):
    p = page
    h = {**HEADERS, "X-Role": "manager"}
    httpx.post(f"{p.srv.base}/api/v1/inventory/items", headers=h, json={
        "sku": "KARTUL", "name": "Kartul", "kind": "ingredient", "uom": "kg"})
    stock_before = httpx.get(f"{p.srv.base}/api/v1/inventory/stock", headers=h).json()
    open_inventory(p)
    p.locator('[data-tab="items"]').click()
    expect(p.locator("#grp-tree")).to_contain_text("Rühmata")

    # 1) group, subgroup in context, item into the subgroup
    p.fill("#grp-new-name", "Kuivained"); p.click("#grp-add")
    expect(p.locator(".grp-node.active")).to_have_text("Kuivained (0)")
    p.fill("#grp-new-name", "Jahu"); p.click("#grp-add")
    expect(p.locator(".grp-node.active")).to_have_text("Jahu (0)")
    expect(p.locator(".grp-pane .section-label")).to_have_text("Kuivained › Jahu")
    p.fill("#item-new-name", "Nisujahu"); p.click("#item-new-add")
    expect(p.locator(".grp-node.active")).to_have_text("Jahu (1)")
    expect(p.locator(".grp-items tr[data-name^=nisujahu]")).to_have_attribute("data-group", "Kuivained › Jahu")

    # 2) a duplicate sibling name
    p.locator(".grp-node", has_text="Kuivained").click()
    expect(p.locator(".grp-pane .section-label")).to_have_text("Kuivained")
    p.fill("#grp-new-name", "jahu"); p.click("#grp-add")
    expect(p.locator("#grp-msg")).to_contain_text("Sellise nimega rühm on siin juba olemas")

    # 3) move with a preview
    p.locator('.grp-node[data-group="none"]').click()
    expect(p.locator(".grp-pane .section-label")).to_have_text("Rühmata kaubad")
    row = p.locator("tr[data-item='KARTUL']")
    expect(row).to_have_attribute("data-group", "Rühmata")
    row.locator(".item-pick").check()
    p.select_option("#move-to", label="Kuivained › Jahu")
    expect(p.locator("#move-plan")).to_contain_text("Kartul: rühmata → Kuivained › Jahu")
    expect(p.locator("#move-plan")).to_contain_text("Laoseis, väärtus ja kood jäävad samaks")
    p.locator('.grp-node[data-group="all"]').click()                        # leaving the plan: nothing moved
    expect(p.locator(".grp-pane .section-label")).to_have_text("Kõik kaubad")
    expect(p.locator("tr[data-item='KARTUL']")).to_have_attribute("data-group", "Rühmata")
    p.locator('.grp-node[data-group="none"]').click()
    expect(p.locator(".grp-pane .section-label")).to_have_text("Rühmata kaubad")
    p.locator("tr[data-item='KARTUL'] .item-pick").check()
    p.select_option("#move-to", label="Kuivained › Jahu")
    p.click("#move-confirm")
    expect(p.locator("tr[data-item='KARTUL']")).to_have_count(0)            # no longer ungrouped
    p.locator('.grp-node[data-group="all"]').click()
    expect(p.locator(".grp-pane .section-label")).to_have_text("Kõik kaubad")
    expect(p.locator("tr[data-item='KARTUL']")).to_have_attribute("data-group", "Kuivained › Jahu")
    p.fill("#item-q", "nisu")
    expect(p.locator("tr[data-item='KARTUL']")).to_be_hidden()
    assert httpx.get(f"{p.srv.base}/api/v1/inventory/stock", headers=h).json() == stock_before

    # 4) archiving a group that still has items is refused, with the reason
    p.locator(".grp-node", has_text="Jahu (2)").click()
    expect(p.locator(".grp-pane .section-label")).to_have_text("Kuivained › Jahu")
    p.click("#grp-archive")
    expect(p.locator("#grp-msg")).to_contain_text("Rühmas on veel 2 aktiivset kaupa")
    expect(p.locator(".grp-node", has_text="Jahu (2)")).not_to_contain_text("arhiivis")


def test_a_large_register_draws_a_part_and_the_server_searches_the_rest(page):
    p = page
    h = {**HEADERS, "X-Role": "manager"}
    with httpx.Client(base_url=p.srv.base, headers=h) as c:
        for i in range(520):
            assert c.post("/api/v1/inventory/items", json={"sku": f"T{i:03d}", "name": f"Toode {i:03d}",
                                                           "kind": "resale", "uom": "pcs"}).status_code == 201
    open_inventory(p)
    p.locator('[data-tab="items"]').click()
    expect(p.locator("#item-cap")).to_have_text("Näitan 500 / 520. Kirjuta otsingusse ja vajuta Enter või vali kitsam rühm.")
    expect(p.locator(".grp-items tbody tr")).to_have_count(500)
    p.fill("#item-q", "toode 517")                     # not among the drawn rows: the server finds it
    p.press("#item-q", "Enter")
    expect(p.locator(".grp-items tbody tr")).to_have_count(1)
    expect(p.locator("tr[data-item='T517']")).to_be_visible()
    expect(p.locator("#item-cap")).to_have_text("")


def _hold_first(p, pattern):
    """Hold only the first answer for `pattern` until released (a slow network); later ones pass."""
    held, seen = [], []
    def handle(route):
        seen.append(1)
        if len(seen) == 1:
            held.append(route)
        else:
            route.continue_()
    p.route(pattern, handle)
    def release():
        for route in held:
            route.fulfill(response=route.fetch())
        held.clear()
    return held, release


def _until(p, cond, what):
    for _ in range(50):
        if cond():
            return
        p.wait_for_timeout(100)
    raise AssertionError(f"{what} did not happen")


def test_a_slow_earlier_tab_does_not_blank_the_register(page):
    """Found by CI: the earlier tab's late answer drew the register into a page no longer shown and
    the visible one stayed at "Laadin…" for good."""
    p = page
    open_inventory(p)
    held_sup, release_sup = _hold_first(p, "**/api/v1/inventory/suppliers")
    held_grp, release_grp = _hold_first(p, "**/api/v1/inventory/item-groups")
    p.locator('[data-tab="invoices"]').click()                 # A: waits for its master data
    _until(p, lambda: held_sup, "the first master-data request")
    p.locator('[data-tab="items"]').click()                    # B: the one now on screen
    _until(p, lambda: held_grp, "the register request")
    release_sup()                                              # A's late answer arrives first
    p.wait_for_timeout(500)
    release_grp()                                              # then B's
    expect(p.locator("#grp-tree")).to_contain_text("Kõik kaubad")
    expect(p.locator("#inv-body")).not_to_contain_text("Laadin")
