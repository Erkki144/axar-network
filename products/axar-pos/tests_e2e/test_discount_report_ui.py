"""Office „Müük" → „Soodustused": what was given away, read on a computer and on a phone, and as a file."""

import os
import uuid

import httpx
import pytest
from playwright.sync_api import expect

from conftest import HEADERS
from test_inventory_ui import page  # noqa: F401 - fixture (server with the event worker)

SHOTS = os.environ.get("SHOTS")


def call(srv, method, path, body, who="anna", role="cashier"):
    r = httpx.request(method, f"{srv.base}{path}", json=body, timeout=10,
                      headers={**HEADERS, "X-Cashier-ID": who, "X-Role": role, "Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code in (200, 201), r.text
    return r.json()


def sell(srv, reg, who, pct=None, **why):
    soup = next(p for p in srv.api("/api/v1/products") if p["name"] == "Päevasupp")
    o = call(srv, "POST", f"/api/v1/registers/{reg}/express-order", {}, who)
    o = call(srv, "PUT", f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "lines": [{"product_id": soup["id"], "quantity": 2}]}, who)
    if pct:
        o = call(srv, "PUT", f"/api/v1/orders/{o['id']}/lines/{soup['id']}/discount", {"version": o["version"], "pct": pct, **why}, who)
    return call(srv, "POST", f"/api/v1/orders/{o['id']}/pay-cash", {"version": o["version"], "register_id": reg, "tendered_cents": 5000}, who)


@pytest.mark.parametrize("width", [1280, 390])
def test_what_was_given_away(page, tmp_path, width):  # noqa: F811
    srv, p = page.srv, page
    p.set_viewport_size({"width": width, "height": 844})
    one, two = [r["id"] for r in srv.api("/api/v1/registers")[:2]]
    p.goto(f"{srv.base}/office/")
    if width < 700:
        p.wait_for_selector("#office-tab-sales", state="attached")
        p.evaluate("document.querySelector('#office-tab-sales').click()")
    else:
        p.click("#office-tab-sales")
    expect(p.locator("#sales-out")).to_contain_text("müüki pole")
    d = call(srv, "POST", "/api/v1/catalog/discounts", {"name": "Tudeng", "pct": 10}, "juhataja", "manager")
    for reg, who in ((one, "anna"), (two, "mart")):
        call(srv, "POST", "/api/v1/drawer/open", {"register_id": reg, "opening_float_cents": 5000}, who)
    sell(srv, one, "anna", 10, discount_id=d["id"])                      # 11,80 -> 10,62
    sell(srv, one, "anna", 5, reason_code="REGULAR")                     # 11,80 -> 11,21
    sell(srv, two, "mart")
    p.click("#sales-today")
    expect(p.locator('#sales-totals [data-fig="net"] dd')).to_have_text("33,63 €")
    expect(p.locator('#sales-totals [data-fig="discounts"] dd')).to_have_text("1,77 €")
    p.click("#sales-by-discount")
    expect(p.locator("#sales-given")).to_have_text("Antud 1,77 €, müüke 2. See on 5 % täishinnast.")
    row = lambda name: p.locator(f'#sales-table tr[data-row="{name}"] td')      # noqa: E731
    expect(row("Tudeng")).to_have_text(["1", "1,18 €"])
    expect(row("Püsiklient · käsitsi")).to_have_text(["1", "0,59 €"])
    expect(p.locator("#sales-givers tbody tr")).to_have_count(1)
    expect(p.locator("#sales-givers tbody td")).to_have_text(["2", "1,77 €"])
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if SHOTS:
        p.screenshot(path=f"{SHOTS}/given_{width}.png", full_page=True)
    with p.expect_download() as got:
        p.click("#sales-csv")
    got.value.save_as(tmp_path / "x.csv")
    assert "KOKKU;2;1,77;" in (tmp_path / "x.csv").read_text("utf-8-sig")
    p.click("#sales-yesterday")                                          # the chosen split stays; a day without sales says so
    expect(p.locator("#sales-out")).to_contain_text("müüki pole")
