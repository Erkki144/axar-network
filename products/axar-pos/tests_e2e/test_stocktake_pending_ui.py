"""Stocktake while the last sales are still on their way to the stock (CI 22.12, #248).

The server refuses to post a count until every sale made before it is booked. In CI the worker was
once slower than the person, and the office stopped at „Pooleli“ until somebody pressed again; the
preview meanwhile showed a shortage that was not there. Here the worker runs only when the test says
so, which makes that moment repeatable. Expected values, by hand:
  10 pcs at € 1.00 in, 3 sold before the count, 6 found: true difference −1 pc (€ 1.00), 6 pcs left.
"""

from __future__ import annotations

import subprocess
import sys

import httpx
import pytest
from playwright.sync_api import expect

from conftest import HEADERS, ROOT, Server
from test_cashier_ui import add, open_drawer, pay

MGR = {**HEADERS, "X-Role": "manager"}
WAITING = "Inventuur kinnitatakse ise"


def call(srv, method, path, body=None):
    r = httpx.request(method, f"{srv.base}{path}", json=body, headers=MGR, timeout=5)
    assert r.status_code in (200, 201), r.text
    return r.json()


def run_worker(srv):
    subprocess.run([sys.executable, "-m", "axar_pos.worker", "--once"], cwd=ROOT, env=srv.env, check=True, timeout=30)


def stock_of(srv, item_id):
    return [(x["qty_micro"], x["value_cents"]) for x in call(srv, "GET", "/api/v1/inventory/stock")
            if x["item_id"] == item_id]


@pytest.fixture
def counting(browser, tmp_path):
    """The count is open and shows its differences; the three sold bottles are not booked yet."""
    srv = Server(tmp_path)                                          # no in-process worker
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    p = ctx.new_page()
    errors: list[str] = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.on("dialog", lambda d: d.accept())
    p.srv, p.posts = srv, []
    p.on("response", lambda r: p.posts.append(r.status) if r.url.endswith("/post") and "/counts/" in r.url else None)

    loc = call(srv, "GET", "/api/v1/admin/locations")["locations"][0]["id"]
    whs = call(srv, "GET", "/api/v1/inventory/warehouses")
    wh = next((w for w in whs if w["location_id"] == loc and w["is_default"]), None) or call(
        srv, "POST", "/api/v1/inventory/warehouses", {"location_id": loc, "code": "W1", "name": "Kohviku ladu",
                                                       "is_default": True})
    item = call(srv, "POST", "/api/v1/inventory/items", {"sku": "LIMPS", "name": "Limonaad", "kind": "resale",
                                                         "uom": "pcs"})
    sup = call(srv, "POST", "/api/v1/inventory/suppliers", {"code": "JOOK", "name": "Jook OÜ"})
    doc = call(srv, "POST", "/api/v1/inventory/documents", {
        "supplier_id": sup["id"], "doc_type": "delivery_note", "doc_no": "J-1", "doc_date": "2026-03-10",
        "warehouse_id": wh["id"], "freight_cents": 0, "matches_document_id": None,
        "lines": [{"item_id": item["id"], "qty_micro": 10_000_000, "net_cents": 1000, "vat_rate_bp": 2400}]})
    call(srv, "POST", f"/api/v1/inventory/documents/{doc['id']}/post")
    offer = next(o for o in call(srv, "GET", "/api/v1/inventory/offers") if o["name"] == "Cappuccino")
    call(srv, "POST", "/api/v1/inventory/sell-item", {"product_id": offer["id"], "item_id": item["id"],
                                                      "as_resale": False})
    p.item = item["id"]
    p.goto(f"{srv.base}/one/")
    p.wait_for_selector("#product-grid .product")
    open_drawer(p)
    add(p, "Cappuccino", 3)
    pay(p, "50,00")
    # Leaving the till before the answer drops the request (CI 22.12): then there is no sale to wait for.
    expect(p.locator("#change-due")).to_have_text("Tagasi 40,10 €")

    p.goto(f"{srv.base}/office/")
    p.click('[data-tab="invoices"]')
    p.click('[data-tab="counts"]')
    p.select_option("#cnt-wh", label=wh["name"])
    p.click("#cnt-new")
    p.locator('.inv-count-lines tr[data-item="LIMPS"] .cnt-qty').fill("6")
    p.locator(".cnt-qty").first.press("Tab")
    expect(p.locator("#cnt-saved")).to_have_text("Kõik loetu on salvestatud.")
    p.uncheck("#cnt-blind")
    expect(p.locator('.inv-count-lines tr[data-item="LIMPS"] .cnt-diff')).to_have_text("−4 tk")
    yield p
    assert errors == [], errors
    ctx.close()
    srv.stop()


def test_preview_says_it_is_not_final_and_corrects_itself_without_losing_typing(counting):
    p = counting
    row = p.locator('.inv-count-lines tr[data-item="LIMPS"]')
    expect(p.locator(".cnt-pending")).to_contain_text("Vahed uuenevad ise")
    row.locator(".cnt-qty").fill("5")                               # typed, not saved
    run_worker(p.srv)
    expect(row.locator(".cnt-diff")).to_have_text("−1 tk")          # of the saved 6
    expect(row.locator(".cnt-book")).to_have_text("7 tk")
    expect(p.locator(".cnt-summary")).to_contain_text("puudujääk 1,00")
    expect(p.locator(".cnt-pending")).to_have_count(0)
    expect(row.locator(".cnt-qty")).to_have_value("5")
    assert p.posts == [] and stock_of(p.srv, p.item) == [(7_000_000, 700)]


def test_one_press_posts_the_count_once_as_soon_as_the_sales_are_booked(counting):
    p = counting
    p.click("#cnt-check")
    p.click("#cnt-post")
    expect(p.locator("#cnt-view-msg")).to_contain_text(WAITING)
    for held in ("#cnt-post", "#cnt-find", "#cnt-cancel", "#cnt-blind", ".cnt-qty"):
        expect(p.locator(held).first).to_be_disabled()              # what was confirmed is what gets posted
    assert stock_of(p.srv, p.item) == [(10_000_000, 1000)]          # nothing booked early
    run_worker(p.srv)
    expect(p.locator("#inv-body .section-label")).to_contain_text("Kinnitatud")
    expect(p.locator("#inv-body")).to_contain_text("puudujääk 1,00")
    assert p.posts[-1] == 200 and set(p.posts[:-1]) == {409}, p.posts
    assert stock_of(p.srv, p.item) == [(6_000_000, 600)]


def test_leaving_the_count_stops_the_waiting_and_posts_nothing(counting):
    p = counting
    p.click("#cnt-check")
    p.click("#cnt-post")
    expect(p.locator("#cnt-view-msg")).to_contain_text(WAITING)
    p.click("#cnt-back")
    expect(p.locator('.inv-counts tr[data-status="draft"]')).to_have_count(1)
    run_worker(p.srv)
    p.wait_for_timeout(2500)                                        # two more rounds would have posted it
    assert set(p.posts) == {409}, p.posts
    expect(p.locator('.inv-counts tr[data-status="draft"]')).to_have_count(1)
    assert stock_of(p.srv, p.item) == [(7_000_000, 700)]


def test_a_stopped_worker_ends_the_waiting_with_a_clear_message_and_a_working_button(counting):
    p = counting
    p.click("#cnt-check")
    p.click("#cnt-post")
    expect(p.locator("#cnt-view-msg")).to_contain_text(WAITING)
    expect(p.locator("#cnt-view-msg")).to_contain_text("Proovi mõne hetke pärast uuesti", timeout=40_000)
    expect(p.locator(".cnt-pending")).to_contain_text("ei ole lõplikud")
    expect(p.locator(".cnt-qty").first).to_be_enabled()
    assert set(p.posts) == {409}
    run_worker(p.srv)
    p.click("#cnt-post")
    expect(p.locator("#inv-body .section-label")).to_contain_text("Kinnitatud")
    assert stock_of(p.srv, p.item) == [(6_000_000, 600)]


@pytest.mark.parametrize("then", ["goes back", "opens another tab"])
def test_a_late_answer_never_replaces_what_was_opened_after_it(counting, then):
    """F85: the blind list is still on its way when the person does the next thing. Before: the late
    answer hid the stock again, or put the count over the page that was opened meanwhile."""
    p = counting
    held = []
    p.route("**/api/v1/inventory/counts/*blind=true", lambda route: held.append(route))
    p.click("#cnt-blind")
    for _ in range(100):
        if held:
            break
        p.wait_for_timeout(50)
    (late,) = held
    expect(p.locator("#cnt-blind")).to_be_disabled()                # one press is one choice until the list is here
    if then == "goes back":
        p.click("#cnt-back")
        opened = p.locator('.inv-counts tr[data-status="draft"]')
    else:
        p.click('[data-tab="writeoffs"]')
        opened = p.locator("#wo-save")
    expect(opened).to_have_count(1)
    with p.expect_response("**/api/v1/inventory/counts/*blind=true"):
        late.continue_()
    p.wait_for_timeout(300)                                         # it would have been drawn by now
    expect(opened).to_have_count(1)
