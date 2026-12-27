"""Office „Täna“, the first page: the day's money, what waits and where it is decided, on a computer and a phone."""

from __future__ import annotations

import re
import sqlite3
import uuid
from datetime import datetime, timedelta

import httpx
import pytest
from playwright.sync_api import expect

from conftest import HEADERS
from test_inventory_ui import page  # noqa: F401 - fixture (server with the event worker)
from test_office_sales_ui import MGR, euro, post, sold


def today(srv) -> dict:
    r = httpx.get(f"{srv.base}/api/v1/admin/today", headers=MGR, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def open_first(page):
    page.goto(f"{page.srv.base}/office/")
    expect(page.locator("#today-figures")).to_be_visible()


def days_ago(srv, drawer_id: int, days: int) -> str:
    """The shift was opened days ago: only a test may move it. Returns that day."""
    con = sqlite3.connect(srv.env["AXAR_POS_DATABASE_URL"].removeprefix("sqlite:///"))
    (at,) = con.execute("SELECT opened_at FROM drawer_sessions WHERE id = ?", (drawer_id,)).fetchone()
    then = datetime.fromisoformat(at) - timedelta(days=days)
    con.execute("UPDATE drawer_sessions SET opened_at = ? WHERE id = ?", (then.isoformat(" "), drawer_id))
    con.commit()
    con.close()
    return today(srv)["waiting"]["old_shifts"][0]["business_date"]


def test_the_office_opens_on_today_with_the_money_of_the_sales_view(page):
    rep = sold(page.srv)["rep"]
    open_first(page)
    expect(page.locator("#office-tab-today")).to_have_attribute("aria-selected", "true")
    net = euro(rep["totals"]["net_cents"])
    expect(page.locator('#today-figures [data-fig="net"] dd')).to_have_text(net)
    expect(page.locator('#today-figures [data-fig="count"] dd')).to_have_text("2")
    page.click("#office-tab-sales")
    expect(page.locator('#sales-totals [data-fig="net"] dd')).to_have_text(net)


def test_a_forgotten_shift_opens_its_own_day_and_sold_out_is_listed(page):
    srv = page.srv
    open_first(page)
    expect(page.locator("#today-nothing")).to_have_text(re.compile("Midagi ei oota"))
    reg, product = srv.api("/api/v1/registers")[0], srv.api("/api/v1/products")[0]
    drawer = post(srv, "/api/v1/drawer/open", {"register_id": reg["id"], "opening_float_cents": 5000})
    day = days_ago(srv, drawer["id"], 2)
    r = httpx.put(f"{srv.base}/api/v1/registers/{reg['id']}/sold-out", timeout=10,
                  headers={**HEADERS, "X-Role": "cashier", "Idempotency-Key": str(uuid.uuid4())},
                  json={"product_id": product["id"], "sold_out": True})
    assert r.status_code == 200, r.text
    page.click("#today-refresh")
    row = page.locator('[data-waits="old_shifts"]')
    expect(row).to_contain_text("1 vahetus on eelmisest päevast sulgemata")
    expect(row).to_contain_text(reg["name"])
    expect(page.locator("#today-sold-out")).to_contain_text(product["name"])
    row.click()
    expect(page.locator("#shift-day")).to_have_value(day)
    expect(page.locator(f'#shift-list [data-drawer="{drawer["id"]}"]')).to_be_visible()


def test_goods_below_the_minimum_lead_to_the_stock_view(page):
    answer = today(page.srv)
    answer["waiting"].update(to_order=3, till_entries=1)
    page.route(re.compile(r"/admin/today"), lambda r: r.fulfill(json=answer))
    open_first(page)
    expect(page.locator('[data-waits="till_entries"]')).to_contain_text("1 kassa kirje vajab")
    page.locator('[data-waits="to_order"]').click()
    expect(page.locator('[data-tab="stock"]')).to_have_attribute("aria-selected", "true")
    page.click("#area-office")
    page.locator('[data-waits="till_entries"]').click()
    expect(page.locator("#office-tab-quarantine")).to_have_attribute("aria-selected", "true")


def test_no_answer_is_said_and_can_be_asked_again(page):
    page.route(re.compile(r"/admin/today"), lambda r: r.abort(), times=1)
    page.goto(f"{page.srv.base}/office/")
    expect(page.locator("#office-body .state-box, #office-body [role=alert]").first).to_be_visible()
    expect(page.locator("#today-figures")).to_have_count(0)
    page.click("#today-refresh")
    expect(page.locator("#today-figures")).to_be_visible()


@pytest.mark.parametrize("width", [390, 1280])
def test_nothing_runs_over_the_edge(page, width):
    sold(page.srv)
    page.set_viewport_size({"width": width, "height": 844})
    open_first(page)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_the_menu_stands_in_groups_at_the_side_and_slides_on_a_phone(page):
    open_first(page)
    expect(page.locator(".office-group")).to_have_text(["Müük ja raha", "Tooted", "Kohad ja inimesed", "Kontroll ja seaded"])
    menu, body = page.locator(".office-tabs"), page.locator("#office-body")
    page.set_viewport_size({"width": 1280, "height": 900})
    m, b = menu.bounding_box(), body.bounding_box()
    assert m["x"] + m["width"] <= b["x"]
    page.click("#office-tab-settings")                                   # the last one is one press away too
    expect(page.locator("#office-tab-settings")).to_have_attribute("aria-selected", "true")
    page.set_viewport_size({"width": 390, "height": 844})
    m, b = menu.bounding_box(), body.bounding_box()
    assert m["y"] + m["height"] <= b["y"] and m["height"] < 80
    page.click("#office-tab-log" if page.locator("#office-tab-log").count() else "#office-tab-staff")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_many_places_take_one_line_and_a_place_opens_its_sales(page):
    srv = page.srv
    sold(srv)
    for n in range(8):
        r = httpx.post(f"{srv.base}/api/v1/admin/locations", headers=MGR, json={"code": f"X{n}", "name": f"Kohvik {n}"}, timeout=10)
        assert r.status_code == 201, r.text
    page.set_viewport_size({"width": 390, "height": 844})
    open_first(page)
    line = page.locator("#place-pick-line")
    expect(line).to_have_text("Müügikohad: kõik (9)")
    assert page.locator("#place-pick").bounding_box()["height"] < 70
    page.locator(".today-place", has_text="Kohvik 3").click()
    expect(page.locator("#office-tab-sales")).to_have_attribute("aria-selected", "true")
    expect(line).to_have_text("Müügikohad: Kohvik 3")
    expect(page.locator("#sales-out")).to_contain_text("müüki pole")
    line.click()
    page.click("#place-all")                                             # it stays open for the next press
    expect(page.locator("#place-all")).to_be_focused()
    expect(page.locator('#sales-totals [data-fig="count"] dd')).to_have_text("2")
    expect(page.locator("#sales-today")).to_have_attribute("aria-pressed", "true")
    page.click("#sales-last-month")
    expect(page.locator("#sales-last-month")).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#sales-today")).to_have_attribute("aria-pressed", "false")
    assert page.locator("#sales-from").input_value().endswith("-01")
