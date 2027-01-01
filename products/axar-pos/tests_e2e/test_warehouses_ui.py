"""Button audit G8 (15.12): extra warehouse from the office.

Found: the office said „Lisa ladu (Ladu)“ but there was no such button; the API existed. Now
Ladu > Laod lists the warehouses, adds one, renames it and chooses which one the place's sales take
stock from. Checked: it is stored (reload) and a till sale really takes the stock from there
(10 kg potatoes at the bar, 3 soups x 0,2 kg -> 9,4 kg)."""

from __future__ import annotations

import re
import time

import httpx
from playwright.sync_api import expect

from test_cashier_ui import add, open_drawer, pay
from test_inventory_ui import open_inventory, open_till, page  # noqa: F401  (fixture)

MGR = {"X-Tenant-ID": "demo", "X-Cashier-ID": "kassa1", "X-Role": "manager"}


def potatoes(srv):
    rows = httpx.get(f"{srv.base}/api/v1/inventory/stock", headers=MGR, timeout=5).json()
    whs = {w["id"]: w["name"] for w in httpx.get(f"{srv.base}/api/v1/inventory/warehouses", headers=MGR,
                                                 timeout=5).json()}
    return {whs[x["warehouse_id"]]: x["qty_micro"] for x in rows if x["name"] == "Kartul"}


def test_add_a_warehouse_and_sell_from_it(page):  # noqa: F811
    p = page
    open_inventory(p)
    p.locator('[data-tab="warehouses"]').click()
    rows = p.locator("table.inv-warehouses tbody tr")
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("müük võtab siit")
    p.click("#wh-save")
    expect(p.locator("#wh-msg")).to_contain_text("Kirjuta lao nimi")
    p.fill("#wh-name", "Baar")
    p.click("#wh-save")
    expect(rows).to_have_count(2)
    bar = rows.filter(has_text="Baar")
    expect(bar).to_contain_text("—")                                  # not the sales one yet
    bar.locator(".wh-rename").click()
    bar.locator(".wh-edit-name").fill("Baarilett")
    bar.locator(".wh-rename-save").click()
    bar = rows.filter(has_text="Baarilett")
    expect(bar).to_have_count(1)

    # 10 kg potatoes arrive at the bar; Päevasupp takes 0,2 kg; the bar becomes the place's sales warehouse
    p.locator('[data-tab="invoices"]').click()
    p.click("#new-invoice")
    p.select_option("#inv-supplier", "new")
    p.fill("#inv-new-supplier", "Talu OÜ")
    p.fill("#inv-no", "B-1")
    p.select_option("#inv-warehouse", label="Baarilett")
    line = p.locator(".inv-line").first
    line.locator(".inv-item").select_option("new")
    line.locator(".inv-new-item").fill("Kartul")
    line.locator(".inv-qty").fill("10")
    line.locator(".inv-net").fill("50,00")
    p.click("#inv-save")
    p.locator("tr[data-doc='B-1'] .inv-post").click()
    expect(p.locator("tr[data-doc='B-1']").first).to_contain_text("Kinnitatud")
    p.locator('[data-tab="recipes"]').click()
    p.locator("button.inv-offer[data-offer='Päevasupp']").click()
    rl = p.locator(".recipe-line").first
    rl.locator(".inv-item").select_option(label="Kartul (kg)")
    rl.locator(".recipe-unit").select_option("base")
    rl.locator(".inv-qty").fill("0,2")
    p.click("#recipe-save")
    expect(p.locator("#recipe-editor")).to_contain_text("Kehtiv versioon 1")

    p.locator('[data-tab="warehouses"]').click()
    rows.filter(has_text="Baarilett").locator(".wh-make-default").click()
    expect(p.locator("#inv-body")).to_contain_text("müük võtab nüüd laost Baarilett")
    p.reload()                                                        # stored, not just shown
    p.click('[data-tab="invoices"]')
    p.locator('[data-tab="warehouses"]').click()
    expect(rows.filter(has_text="Baarilett")).to_contain_text("müük võtab siit")
    expect(p.locator("table.inv-warehouses td", has_text=re.compile("^müük võtab siit$"))).to_have_count(1)

    open_till(p)
    open_drawer(p)
    add(p, "Päevasupp", 3)
    pay(p, "17,70")
    p.click("#next-customer")
    for _ in range(80):
        if potatoes(p.srv).get("Baarilett") == 9_400_000:
            break
        time.sleep(0.1)
    assert potatoes(p.srv) == {"Baarilett": 9_400_000}               # 3 x 0,2 kg from the bar, nowhere else
