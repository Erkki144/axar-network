"""Ladu > Tootmine „Mida valmis teha“: the evening before, the cook sees how many batches to make, and books them when made."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import os
import sqlite3
import uuid
from zoneinfo import ZoneInfo

import httpx
import pytest
from playwright.sync_api import expect

from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)

MGR = {"X-Tenant-ID": "demo", "X-Cashier-ID": "kassa1", "X-Role": "manager"}
KG = 1_000_000
SHOTS = os.environ.get("AXAR_SHOTS")


def post(srv, path, body):
    r = httpx.post(srv.base + path, json=body, headers={**MGR, "Idempotency-Key": str(uuid.uuid4())}, timeout=5)
    assert r.status_code in (200, 201), r.text
    return r.json()


def shot(p, name):
    if SHOTS:
        p.screenshot(path=f"{SHOTS}/{name}-{p.viewport_size['width']}.png", full_page=True)


@pytest.fixture
def kitchen(page):  # noqa: F811
    srv = page.srv
    wh = next(w["id"] for w in httpx.get(srv.base + "/api/v1/inventory/warehouses", headers=MGR, timeout=5).json() if w["is_default"])
    pot = post(srv, "/api/v1/inventory/items", {"name": "Kartul", "kind": "ingredient", "uom": "kg"})["id"]
    soup = post(srv, "/api/v1/inventory/items", {"name": "Supp portsjon", "kind": "finished", "uom": "pcs"})["id"]
    post(srv, "/api/v1/inventory/recipes", {"output_item_id": soup, "valid_from": "2026-01-01", "yield_micro": 10 * KG,
                                            "lines": [{"item_id": pot, "qty_micro": 2 * KG}]})
    return {"srv": srv, "wh": wh, "pot": pot, "soup": soup, "p": page}


def sold(k, days_ahead, amounts):
    day = datetime.now(ZoneInfo("Europe/Tallinn")).date() + timedelta(days=days_ahead)
    db = sqlite3.connect(k["srv"].env["AXAR_POS_DATABASE_URL"].removeprefix("sqlite:///"), timeout=10)
    for n, q in zip(range(4, 0, -1), amounts):
        d: date = day - timedelta(days=7 * n)
        db.execute("insert into stock_movements (tenant_id,item_id,warehouse_id,kind,qty_micro,value_cents,cogs_cents,ref_type,ref_id,ref_line,"
                   "negative_stock,business_date,created_at) values ('demo',?,?,'sale_consumption',?,0,0,'test',?,0,0,?,?)",
                   (k["soup"], k["wh"], -q * KG, f"t{d}", d.isoformat(), f"{d} 10:00:00.000000"))
    db.commit(); db.close()


def batches(k):
    return len(httpx.get(k["srv"].base + "/api/v1/inventory/production", headers=MGR, timeout=5).json())


@pytest.mark.parametrize("width", [1280, 390])
def test_the_cook_sees_how_much_and_books_it_with_one_press(kitchen, width):
    k, p = kitchen, kitchen["p"]
    p.set_viewport_size({"width": width, "height": 900})
    sold(k, 1, (18, 22, 20, 21))
    open_inventory(p)
    p.locator('[data-tab="production"]').click()
    row = p.locator(f'.prep-row[data-item="{k["soup"]}"]')
    expect(row).to_contain_text("kulu: 18, 22, 20, 21, keskmiselt 20,25 tk. Laos 0 tk.")
    expect(row.locator("input")).to_have_value("3")
    expect(row).to_contain_text("Valmib 30 tk")
    expect(p.locator(".prep-short")).to_contain_text("Kartul: vaja 6 kg, laos 0 kg, puudu 6 kg")
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    shot(p, "ettevalmistus")
    row.locator("input").fill("0")
    row.locator("input").press("Enter")
    expect(row).to_contain_text("täisarv")
    row.locator("input").fill("2")
    expect(row).to_contain_text("Valmib 20 tk")
    row.locator(".primary-btn").dblclick()                         # a double press books once
    expect(p.locator("#prep-plan")).to_contain_text("Toodetud 20 tk Supp portsjon")
    expect(row.locator("input")).to_have_value("1")               # 0.25 of a portion is still missing: one more batch
    expect(p.locator("table.inv-batches tbody tr")).to_have_count(1)
    assert batches(k) == 1
    row.locator(".primary-btn").click()
    expect(p.locator("#prep-plan")).to_contain_text("Homseks on kõike piisavalt")
    shot(p, "ettevalmistus-valmis")
    p.click("#prep-day-0")
    expect(p.locator("#prep-day-0")).to_have_attribute("aria-pressed", "true")
    expect(p.locator("#prep-day-0")).to_be_focused()


def test_a_lost_answer_books_once_and_a_recipe_being_written_stays(kitchen):
    k, p = kitchen, kitchen["p"]
    sold(k, 1, (10, 10, 10, 10))
    open_inventory(p)
    p.locator('[data-tab="production"]').click()
    p.select_option("#prod-item", str(k["soup"]))
    p.fill("#prod-yield", "12")                                   # half written
    row = p.locator(f'.prep-row[data-item="{k["soup"]}"]')

    def lose(route):
        if route.request.method != "POST":
            return route.fallback()
        route.fetch()                                              # the server books it; the answer never comes
        route.abort()
    p.route("**/api/v1/inventory/production", lose)
    row.locator(".primary-btn").click()
    expect(row.locator(".pay-state")).to_be_visible()
    p.unroute("**/api/v1/inventory/production")
    row.locator(".primary-btn").click()
    expect(p.locator("#prep-plan")).to_contain_text("Homseks on kõike piisavalt")
    assert batches(k) == 1
    expect(p.locator("#prod-yield")).to_have_value("12")


def test_without_enough_sales_nothing_is_guessed(kitchen):
    k, p = kitchen, kitchen["p"]
    open_inventory(p)
    p.locator('[data-tab="production"]').click()
    expect(p.locator("#prep-plan")).to_contain_text("Müüki on veel liiga vähe, et kogust öelda: Supp portsjon.")
    expect(p.locator(".prep-row")).to_have_count(0)
