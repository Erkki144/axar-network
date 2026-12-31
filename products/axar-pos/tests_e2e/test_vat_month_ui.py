"""Office „Müügiaruanded" → „Käibemaks": what the accountant asks for, with one press for the last month."""

import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from playwright.sync_api import expect

from test_discount_report_ui import call, sell
from test_inventory_ui import page  # noqa: F401 - fixture (server with the event worker)

SHOTS = os.environ.get("SHOTS")


@pytest.mark.parametrize("width", [1280, 390])
def test_sales_by_the_rate(page, tmp_path, width):  # noqa: F811
    srv, p = page.srv, page
    p.set_viewport_size({"width": width, "height": 844})
    reg = srv.api("/api/v1/registers")[0]["id"]
    call(srv, "POST", "/api/v1/drawer/open", {"register_id": reg, "opening_float_cents": 5000})
    sold = sell(srv, reg, "anna")                                                      # 11,80
    p.goto(f"{srv.base}/office/")
    p.wait_for_selector("#office-tab-sales", state="attached")
    p.evaluate("document.querySelector('#office-tab-sales').click()")
    p.click("#sales-by-vat")
    euro = lambda c: f"{c // 100},{c % 100:02d} €"                                     # noqa: E731
    three = [euro(11_80 - sold["vat_cents"]), euro(sold["vat_cents"]), "11,80 €"]
    expect(p.locator("#sales-table tbody td")).to_have_text(three)
    expect(p.locator("#sales-table tfoot td")).to_have_text(three)
    expect(p.locator("#sales-table tbody th")).to_have_text(["24 %"])
    expect(p.locator("#sales-out")).to_contain_text("Ostude käibemaksu siin ei ole.")
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    # A big month fits as well: nothing is cut off at the edge of the table's box.
    p.evaluate("document.querySelectorAll('#sales-table td').forEach((x) => { x.textContent = '1 234 567,89 €'; })")
    assert p.evaluate("(() => { const b = document.querySelector('.report-scroll'); return b.scrollWidth <= b.clientWidth; })()")
    p.click("#sales-by-hour")
    p.click("#sales-by-vat")
    if SHOTS:
        p.screenshot(path=f"{SHOTS}/vat_{width}.png", full_page=True)
    with p.expect_download() as got:
        p.click("#sales-csv")
    got.value.save_as(tmp_path / "x.csv")
    assert f"KOKKU;{three[0][:-2]};{three[1][:-2]};11,80;0,00" in (tmp_path / "x.csv").read_text("utf-8-sig")
    p.click("#sales-last-month")
    today = datetime.now(ZoneInfo("Europe/Tallinn")).date()                            # the place's day, not the browser's: they differ around midnight
    end = today.replace(day=1) - timedelta(days=1)
    expect(p.locator("#sales-to")).to_have_value(end.isoformat())
    expect(p.locator("#sales-from")).to_have_value(end.replace(day=1).isoformat())
