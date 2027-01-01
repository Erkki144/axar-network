"""Owner 30.12 („kas avatud arved on ka olemas?“): the open bills in one list, at the till and in the office.

Laud 01 has Päevasupp + Kohv (8,40), Laud 02 has Kohv (2,50). At the till one press shows what each owes and one more
opens it; in the office the first page counts them and the list says since when, by whom and what is on them."""

import os
import re

import pytest
from playwright.sync_api import expect

from test_cashier_ui import open_drawer
from test_inventory_ui import page  # noqa: F401 - fixture (server with the event worker)
from test_table_transfer_ui import open_table

SHOTS = os.environ.get("SHOTS")


def shot(p, name):
    if SHOTS:
        p.screenshot(path=f"{SHOTS}/{name}.png")


def two_tables(p):
    open_drawer(p)
    p.click('[data-mode="tables"]')
    expect(p.locator("#table-grid .table-card").first).to_be_visible()
    expect(p.locator("#open-bills")).to_be_hidden()                                       # nothing is open: no button
    open_table(p, "Laud 01", ["Päevasupp", "Kohv"])
    if p.viewport_size["width"] <= 640:
        p.click("#table-others")                                                         # a phone shows the chosen table alone
    open_table(p, "Laud 02", ["Kohv"])


@pytest.mark.parametrize("size", ["laptop", "phone"])
def test_the_till_lists_what_every_table_owes_and_opens_one(size, request, server):
    p = request.getfixturevalue(size)
    two_tables(p)
    p.click('[data-mode="tables"]')
    expect(p.locator("#open-bills")).to_have_text("Avatud arved (2)")
    p.click("#open-bills")
    expect(p.locator("#open-bills-sum")).to_have_text("2 arvet · maksta 10,90 €")
    expect(p.locator(".open-bill .open-bill-sum")).to_have_text(["8,40 €", "2,50 €"])
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    shot(p, f"openbills_till_{size}")
    p.locator(".open-bill", has_text="Laud 01").click()
    expect(p.locator("#modal")).to_be_hidden()
    expect(p.locator('.table-card[data-table].selected')).to_contain_text("Laud 01")
    expect(p.get_by_role("complementary", name="Ostukorv")).to_contain_text("Päevasupp")


def test_when_the_list_does_not_come_the_till_says_so_and_tries_again(laptop, server):
    two_tables(laptop)
    laptop.route("**/api/v1/open-bills", lambda r: r.abort())
    laptop.click("#open-bills")
    expect(laptop.locator("#open-bills-sum")).to_contain_text("Arveid ei saanud laadida")
    laptop.unroute("**/api/v1/open-bills")
    laptop.get_by_role("button", name="Proovi uuesti").click()
    expect(laptop.locator(".open-bill")).to_have_count(2)


@pytest.mark.parametrize("width", [1366, 390])
def test_the_office_shows_them_and_a_new_one_comes_by_itself(page, width):  # noqa: F811
    from test_discount_report_ui import call
    srv, p = page.srv, page
    p.set_viewport_size({"width": width, "height": 800})
    goods = {x["name"]: x["id"] for x in srv.api("/api/v1/products")}
    tables = {t["name"]: t["id"] for t in srv.api("/api/v1/tables")}

    def order(table, names):
        o = call(srv, "POST", f"/api/v1/tables/{tables[table]}/order", {})
        call(srv, "PUT", f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "lines": [{"product_id": goods[n], "quantity": 1} for n in names]})
    order("Laud 01", ["Päevasupp", "Kohv"])
    p.goto(f"{srv.base}/office/")
    p.click("#today-fig-open_bills")
    expect(p.locator("#open-bills-sum")).to_have_text(re.compile(r"^1 arve · maksta 8,40 € · seis kell \d\d:\d\d$"))
    row = p.locator("#open-bills-list tbody tr")
    expect(row).to_have_count(1)
    row.locator("summary").click()
    expect(row).to_contain_text("1 × Päevasupp")
    order("Laud 02", ["Kohv"])
    expect(p.locator("#open-bills-sum")).to_have_text(re.compile("^2 arvet · maksta 10,90 €"), timeout=15000)
    expect(row.first).to_contain_text("1 × Päevasupp")                                     # what was open stays open
    assert row.first.locator("details").evaluate("(x) => x.open")
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    shot(p, f"openbills_office_{width}")
