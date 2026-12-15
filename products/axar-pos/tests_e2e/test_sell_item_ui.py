"""Button audit G8 (15.12): a menu product that sells a stock item as it is (a bottle of water).

Found: the office could create stock items only as ingredients and had no way to say "this menu product
sells that stock item" - the server endpoint existed, the button did not. Now: a new item on a purchase
invoice may be a resale good, and Ladu > Retseptid > "Müüb laokaupa" links (and unlinks) it. The till
sale then takes one unit off the stock; after an unlink it takes nothing."""

from __future__ import annotations

import time

import httpx
from playwright.sync_api import expect

from test_cashier_ui import add, open_drawer, pay
from test_inventory_ui import open_inventory, open_till, page  # noqa: F401  (fixture)

MGR = {"X-Tenant-ID": "demo", "X-Cashier-ID": "kassa1", "X-Role": "manager"}


def bottles(srv):
    rows = httpx.get(f"{srv.base}/api/v1/inventory/stock", headers=MGR, timeout=5).json()
    return next((x["qty_micro"] // 1_000_000 for x in rows if x["name"] == "Vesi pudel"), None)


def wait_bottles(srv, n):
    for _ in range(80):
        if bottles(srv) == n:
            return
        time.sleep(0.1)
    assert bottles(srv) == n


def test_link_a_resale_good_to_a_menu_product_and_sell_it(page):  # noqa: F811
    p = page
    open_inventory(p)
    p.click("#new-invoice")
    p.select_option("#inv-supplier", "new")
    p.fill("#inv-new-supplier", "Vesi OÜ")
    p.fill("#inv-no", "V-1")
    line = p.locator(".inv-line").first
    line.locator(".inv-item").select_option("new")
    line.locator(".inv-new-item").fill("Vesi pudel")
    line.locator(".inv-new-uom").select_option("pcs")
    line.locator(".inv-new-kind").select_option("resale")
    line.locator(".inv-qty").fill("10")
    line.locator(".inv-net").fill("5,00")
    p.click("#inv-save")
    p.locator("tr[data-doc='V-1'] .inv-post").click()
    expect(p.locator("tr[data-doc='V-1']").first).to_contain_text("Kinnitatud")

    p.locator('[data-tab="recipes"]').click()
    offer = p.locator("button.inv-offer[data-offer='Mineraalvesi 0,5 l']")
    offer.click()
    p.locator('[data-stock-view="item"]').click()
    p.click("#sell-item-save")
    expect(p.locator("#sell-item-msg")).to_contain_text("Vali kaup")
    p.select_option("#sell-item", label="Vesi pudel (tk)")
    p.click("#sell-item-save")
    expect(offer).to_contain_text("laokaup: Vesi pudel")
    expect(p.locator('[data-stock-view="item"]')).to_have_attribute("aria-selected", "true")
    # the recipe view tells why there is no recipe editor now
    p.locator('[data-stock-view="recipe"]').click()
    expect(p.locator("#recipe-editor")).to_contain_text("müüb praegu laokaupa „Vesi pudel“")
    p.reload()
    p.click("#area-inventory")
    p.locator('[data-tab="recipes"]').click()
    expect(p.locator("button.inv-offer[data-offer='Mineraalvesi 0,5 l']")).to_contain_text("laokaup: Vesi pudel")

    open_till(p)
    open_drawer(p)
    add(p, "Mineraalvesi 0,5 l", 2)
    pay(p, "10,00")
    p.click("#next-customer")
    wait_bottles(p.srv, 8)                                          # one bottle per water sold

    open_inventory(p)
    p.locator('[data-tab="recipes"]').click()
    p.locator("button.inv-offer[data-offer='Mineraalvesi 0,5 l']").click()
    p.click("#sell-item-unlink")
    expect(p.locator("button.inv-offer[data-offer='Mineraalvesi 0,5 l']")).to_contain_text("laoga sidumata")
    open_till(p)
    add(p, "Mineraalvesi 0,5 l", 1)
    pay(p, "5,00")
    p.click("#next-customer")
    time.sleep(1.5)
    assert bottles(p.srv) == 8                                      # unlinked: nothing taken off
