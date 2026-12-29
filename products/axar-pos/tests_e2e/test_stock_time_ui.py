"""F156: the office says when things happened. An invoice typed in after the shelves were counted asks one question; a
movement can be booked with its own time; every counted number shows its hour; a paper count carries its date."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from playwright.sync_api import expect

from test_easy_count_ui import counted, shelf  # noqa: F401  (fixture)
from test_inventory_ui import page  # noqa: F401  (fixture)
from test_stock_forms_ui import tab
from test_stocktake_ui import call, stock_of


def ago(minutes):
    """What a person would type: the time on the wall in Estonia (a whole minute, as the box takes it)."""
    return (datetime.now(ZoneInfo("Europe/Tallinn")) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M")


def shot(p, name):
    if os.environ.get("AXAR_SHOTS"):
        p.wait_for_timeout(200)
        p.screenshot(path=f"{os.environ['AXAR_SHOTS']}/{name}-{p.viewport_size['width']}.png", full_page=True)


def count_lemonade(p, number):
    row = p.locator('tr[data-item="LIMPS"]')
    row.locator(".cnt-qty").fill(str(number))
    row.locator(".cnt-qty").press("Tab")
    expect(p.locator("#cnt-saved")).to_have_text("Kõik loetu on salvestatud.")
    expect(row.locator(".cnt-at")).to_contain_text("loetud ")
    p.click("#cnt-check")
    p.click("#cnt-post")
    expect(p.locator("#inv-body")).to_contain_text("Kinnitatud")


@pytest.mark.parametrize(("answer", "left"), [("before", 30), ("after", 36)])
def test_an_invoice_typed_in_after_the_count_asks_once_whether_the_goods_were_counted(shelf, answer, left):  # noqa: F811
    p = shelf
    count_lemonade(p, 30)                                                  # six of a new delivery already stand there
    sup = call(p.srv, "GET", "/api/v1/inventory/suppliers")[0]["id"]
    wh = call(p.srv, "GET", f"/api/v1/inventory/counts/{p.count}")["warehouse_id"]
    call(p.srv, "POST", "/api/v1/inventory/documents", {
        "supplier_id": sup, "doc_type": "invoice", "doc_no": "A-77", "doc_date": p.evaluate("new Date().toISOString().slice(0, 10)"),
        "warehouse_id": wh, "freight_cents": 0, "matches_document_id": None,
        "lines": [{"item_id": p.lemon, "qty_micro": 6_000_000, "net_cents": 600, "vat_rate_bp": 2400}]})
    tab(p, "invoices")
    row = p.locator('tr[data-doc="A-77"]')
    row.locator(".inv-post").click()
    expect(row.locator(".inv-came")).to_contain_text("Kas selle arve kaup oli siis juba riiulis?")
    expect(row.locator(".inv-came")).to_contain_text("Limonaad")
    shot(p, "arve")
    assert stock_of(p.srv, p.lemon)[0][0] == 30_000_000                    # nothing before the answer
    row.locator(f".inv-came-{answer}").click()
    expect(p.locator('tr[data-doc="A-77"] .inv-post')).to_have_count(0)
    assert stock_of(p.srv, p.lemon)[0][0] == left * 1_000_000
    if answer == "before":
        tab(p, "counts")
        p.click('tr[data-status="posted"] .cnt-open')
        expect(p.locator('tr[data-item="LIMPS"] .cnt-late')).to_have_text(
            "Hiljem jõudis kohale varasem sissetulek: 6 tk. Loetud kogus jäi kehtima.")
        shot(p, "kinnitatud")


def test_a_bottle_broken_before_the_count_is_booked_with_its_own_time(shelf):  # noqa: F811
    p = shelf
    count_lemonade(p, 23)
    tab(p, "writeoffs")
    p.select_option("#wo-item", label="Limonaad (tk)")
    p.fill("#wo-qty", "1")
    expect(p.locator("#wo-when")).to_be_hidden()                           # the ordinary way has no extra field
    p.locator(".when-open").click()
    expect(p.locator("#wo-when")).to_be_focused()
    p.fill("#wo-when", ago(90))
    shot(p, "mahakandmine")
    p.click("#wo-save")
    expect(p.locator("#inv-body")).to_contain_text("Maha kantud: Limonaad 1 tk")
    assert stock_of(p.srv, p.lemon)[0][0] == 23_000_000                    # the counted number stands
    p.fill("#wo-qty", "1")
    p.click("#wo-save")
    expect(p.locator("#wo-msg")).to_contain_text("Vali kaup.")             # F158: it was the first goods of the list
    p.select_option("#wo-item", label="Limonaad (tk)")
    p.fill("#wo-qty", "1")
    with p.expect_response(lambda r: r.url.endswith("/write-offs") and r.request.method == "POST") as done:
        p.click("#wo-save")
    assert done.value.status == 201 and done.value.request.post_data_json["happened_at"] is None
    assert stock_of(p.srv, p.lemon)[0][0] == 22_000_000                    # this one broke now


def test_a_paper_count_carries_the_date_and_time_it_was_made(shelf):  # noqa: F811
    p = shelf
    p.click("#cnt-back")
    p.locator(".when-open").click()
    p.fill("#cnt-when", ago(-30))
    p.click("#cnt-new")
    expect(p.locator("#cnt-msg")).to_contain_text("tulevikus")
    shot(p, "algus")
    p.fill("#cnt-when", ago(0))
    typed = datetime.fromisoformat(p.input_value("#cnt-when")).replace(tzinfo=ZoneInfo("Europe/Tallinn")).astimezone(UTC)
    p.click("#cnt-new")
    expect(p.locator(".inv-count-lines")).to_be_visible()
    expect(p.locator("#inv-body .section-label").first).to_contain_text("loetud ")
    made = next(c for c in call(p.srv, "GET", "/api/v1/inventory/counts") if c["id"] != p.count)
    assert datetime.fromisoformat(made["as_of"]) == typed          # the browser itself is set to another zone
