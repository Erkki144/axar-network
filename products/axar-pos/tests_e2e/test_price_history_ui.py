"""Stock card → „Ostuhinnad": what the goods have cost, on a computer and on a phone."""

import os

import httpx
import pytest
from playwright.sync_api import expect

from conftest import HEADERS
from test_inventory_ui import page  # noqa: F401  (fixture)

SHOTS = os.environ.get("SHOTS")


@pytest.mark.parametrize("width", [1280, 390])
def test_the_price_of_flour_through_the_year(page, width):  # noqa: F811
    p, srv = page, page.srv
    p.set_viewport_size({"width": width, "height": 844})
    h = {**HEADERS, "X-Role": "manager"}
    url = f"{srv.base}/api/v1/inventory"

    def post(path, body=None):
        r = httpx.post(f"{url}{path}", headers=h, json=body)
        assert r.status_code in (200, 201), r.text
        return r.json()

    wh = next(w for w in httpx.get(f"{url}/warehouses", headers=h).json() if w["is_default"])["id"]
    flour = post("/items", {"sku": "JAHU-T14", "name": "Jahu T14", "kind": "ingredient", "uom": "kg"})["id"]
    mill, shop = (post("/suppliers", {"code": c, "name": n})["id"] for c, n in (("VESKI", "Veski OÜ"), ("HULGI", "Hulgi AS")))

    def buy(sup, no, day, net):
        d = post("/documents", {"supplier_id": sup, "doc_type": "invoice", "doc_no": no, "doc_date": day, "warehouse_id": wh, "freight_cents": 0,
                                "lines": [{"item_id": flour, "qty_micro": 10_000_000, "net_cents": net, "vat_rate_bp": 2400}]})
        post(f"/documents/{d['id']}/post")

    buy(mill, "V-1", "2026-01-10", 1000)
    buy(shop, "H-1", "2026-02-10", 1200)
    buy(mill, "V-2", "2026-03-10", 1100)
    p.goto(f"{srv.base}/office/")
    p.wait_for_selector("[data-tab=stock]", state="attached")
    p.evaluate("document.querySelector('[data-tab=stock]').click()")
    p.get_by_role("button", name="Laokaart: Jahu T14").click()
    p.locator("#inv-prices summary").click()
    box = p.locator("#inv-prices")
    expect(box).to_contain_text("Viimati 1,10 €/kg (10.03.2026, Veski OÜ). Odavaim 1,00 €/kg, kalleim 1,20 €/kg.")
    rows = box.locator("tbody tr")
    expect(rows).to_have_count(3)
    for i, words in enumerate((["V-2", "1,10 €/kg", "+10 %"], ["H-1", "1,20 €/kg", "esimene"], ["V-1", "1,00 €/kg", "esimene"])):
        for w in words:
            expect(rows.nth(i)).to_contain_text(w)
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if SHOTS:
        p.screenshot(path=f"{SHOTS}/buys_{width}.png", full_page=True)
    # Opened again after a new purchase it shows the new price; the card itself was redrawn by the live event.
    buy(mill, "V-3", "2026-03-20", 990)
    expect(p.locator("table.inv-card tbody tr")).to_have_count(4)
    expect(rows).to_have_count(3)
    p.locator("#inv-prices > summary").click()
    p.locator("#inv-prices > summary").click()
    expect(rows).to_have_count(4)
    expect(rows.first).to_contain_text("−10 %")
