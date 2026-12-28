"""Groups (owner 28.12): goods in stock and products on sale are kept in groups the same way.

A tree beside the list, ticks, one bar that shows what would change before anything is written, and an order of
the groups that is the order at the till.
"""

from __future__ import annotations

import os

import pytest
from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)
from test_stocktake_ui import call


@pytest.fixture(params=[(1280, 800), (390, 844)], ids=["computer", "phone"])
def office(page, request):  # noqa: F811
    p = page
    p.set_viewport_size({"width": request.param[0], "height": request.param[1]})
    p.goto(f"{p.srv.base}/office/")
    p.click("#office-tab-catalog")
    expect(p.locator(".cat-products")).to_be_visible()
    return p


def shot(p, name):
    if os.environ.get("AXAR_SHOTS"):
        p.screenshot(path=f"{os.environ['AXAR_SHOTS']}/{name}-{p.viewport_size['width']}.png", full_page=True)


def node(p, name):
    return p.locator("#cat-tree .grp-node", has_text=name)


def tick(p, *names):
    for n in names:
        p.locator(".cat-products").get_by_label(f"Vali {n}", exact=True).check()


def menu(p):
    """The headings of the till's own menu, from top to bottom."""
    p.goto(f"{p.srv.base}/one/")
    expect(p.locator("#product-grid .menu-group").first).to_be_visible()
    return p.locator("#product-grid .menu-group").all_inner_texts()


def products(p):
    return {x["name"]: x for x in call(p.srv, "GET", "/api/v1/catalog/products")}


def test_the_headings_become_groups_products_move_and_the_till_follows(office):
    p = office
    before = menu(p)
    p.goto(f"{p.srv.base}/office/")
    p.click("#office-tab-catalog")
    expect(p.locator("#cat-old")).to_contain_text("Kohv")
    p.click("#cat-adopt")
    expect(p.locator("#cat-group-msg")).to_contain_text("Rühmad tehtud")
    expect(p.locator("#cat-old")).to_have_count(0)
    assert {x.lower() for x in menu(p)} == {x.lower() for x in before}                 # nobody at the till notices

    p.goto(f"{p.srv.base}/office/")
    p.click("#office-tab-catalog")
    was = products(p)
    expect(p.locator("#move-bar")).to_be_hidden()                                      # no ticks, no bar
    tick(p, "Tee", "Latte")
    expect(p.locator(".grp-count")).to_have_text("Valitud 2 toodet")
    p.select_option("#move-to", label="Joogid")
    expect(p.locator("#move-plan")).to_contain_text("Latte: Kohv → Joogid")
    p.select_option("#move-to", label="Toit")                                          # another choice, another plan
    expect(p.locator("#move-plan")).to_contain_text("Latte: Kohv → Toit")
    expect(p.locator("#move-plan")).not_to_contain_text("Joogid")
    assert products(p) == was                                                          # looking writes nothing
    p.select_option("#move-to", label="Joogid")
    expect(p.locator("#move-plan")).to_contain_text("Tee: Kohv → Joogid")
    shot(p, "tosta")
    p.click("#move-confirm")
    expect(p.locator("#cat-group-msg")).to_contain_text("Tõstetud 2 toodet: Joogid.")
    now = products(p)
    assert now["Latte"]["group"] == now["Tee"]["group"] == "Joogid"
    for k in ("tax_category", "prep_station", "price_cents"):
        assert now["Latte"][k] == was["Latte"][k]

    node(p, "Joogid").click()
    expect(p.locator("#cat-products .grp-pane .section-label").first).to_have_text("Joogid")
    expect(p.locator(".cat-products tbody tr[data-product]")).to_have_count(4)
    expect(p.locator("#group-up")).to_be_disabled()
    p.click("#group-down")
    expect(p.locator("#cat-group-msg")).to_contain_text("Joogid on nüüd 2. kohal, ka kassas.")
    p.click("#group-down")
    expect(p.locator("#cat-group-msg")).to_contain_text("3. kohal")
    expect(p.locator("#group-down")).to_be_disabled()
    shot(p, "ryhm")
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    p.click("#cat-to-new")                                                             # a new product comes to this group
    expect(p.locator("#new-group option:checked")).to_have_text("Joogid")
    seen = [x.lower() for x in menu(p)]
    assert seen.index("joogid") > seen.index("toit") > seen.index("kohv"), seen


def test_a_group_archived_meanwhile_is_refused_in_words(office):
    p = office
    g = call(p.srv, "POST", "/api/v1/catalog/groups", {"name": "Hooaeg"})
    p.reload()
    p.click("#office-tab-catalog")
    tick(p, "Tee")
    p.select_option("#move-to", label="Hooaeg")
    expect(p.locator("#move-confirm")).to_be_visible()
    call(p.srv, "PUT", f"/api/v1/catalog/groups/{g['id']}", {"name": "Hooaeg", "active": False})
    p.click("#move-confirm")
    expect(p.locator("#move-plan")).to_contain_text("arhiveeritud")
    assert products(p)["Tee"]["group_id"] is None
    p.click("#move-none")
    expect(p.locator("#move-bar")).to_be_hidden()


def test_goods_in_stock_are_kept_the_same_way_and_show_what_there_is(page):  # noqa: F811
    p = page
    dry = call(p.srv, "POST", "/api/v1/inventory/item-groups", {"name": "Kuivained", "parent_id": None})["id"]
    flour = call(p.srv, "POST", "/api/v1/inventory/item-groups", {"name": "Jahud", "parent_id": dry})["id"]
    for sku, name, group in (("J1", "Nisujahu", flour), ("J2", "Rukkijahu", flour), ("S1", "Sool", None), ("S2", "Suhkur", None)):
        call(p.srv, "POST", "/api/v1/inventory/items", {"sku": sku, "name": name, "kind": "ingredient", "uom": "kg", "group_id": group})
    open_inventory(p)
    p.click('[data-tab="items"]')
    expect(p.locator("#grp-tree .grp-node", has_text="Kuivained")).to_have_text("Kuivained (2)")     # with what is below it
    expect(p.locator(".grp-items .list-group-name", has_text="Kuivained › Jahud")).to_be_visible()
    expect(p.locator('tr[data-item="J1"] .item-left')).to_have_text("– kg")
    p.fill("#item-q", "s")                                                             # only what is in sight is taken
    p.locator('tr[data-item="S1"] .item-pick').check()
    p.fill("#item-q", "su")
    expect(p.locator('tr[data-item="S1"]')).to_be_hidden()
    p.fill("#item-q", "s")
    p.click("#move-all")
    seen = p.locator(".grp-items tr[data-item]:visible").count()
    expect(p.locator(".grp-count")).to_have_text(f"Valitud {seen} kaupa")
    p.click("#move-none")
    p.fill("#item-q", "")
    for x in ("S1", "S2"):
        p.locator(f'tr[data-item="{x}"] .item-pick').check()
    p.select_option("#move-to", label="Kuivained")
    p.click("#move-confirm")
    expect(p.locator("#grp-msg")).to_contain_text("Tõstetud 2 kaupa: Kuivained.")
    expect(p.locator("#grp-tree .grp-node", has_text="Kuivained")).to_have_text("Kuivained (4)")
