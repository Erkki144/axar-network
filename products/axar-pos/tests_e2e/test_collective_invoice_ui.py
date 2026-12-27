"""One supplier invoice for several delivery notes: tick the notes, put the prices right, save."""

from __future__ import annotations

import os

import httpx
import pytest
from playwright.sync_api import expect

from test_delivery_note_ui import KG, MGR, balance, get, note, row
from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)


def in_stock(p, no, net, freight=""):
    note(p, no, net, new=no == "SL-1")
    if freight:
        p.fill("#inv-freight", freight)
    p.click("#inv-save")
    row(p, no).locator(".inv-post").click()
    expect(row(p, no)).to_contain_text("Kinnitatud")


@pytest.mark.parametrize("width", [1280, 390])
def test_the_invoice_of_a_week(page, width):  # noqa: F811
    p = page
    open_inventory(p)
    for no, freight in (("SL-1", "2,00"), ("SL-2", "3,00"), ("SL-3", "")):
        in_stock(p, no, "50,00", freight)
    p.set_viewport_size({"width": width, "height": 844})
    row(p, "SL-1").locator(".inv-from-note").click()
    pick = lambda no: p.locator("#inv-notes label", has_text=no).locator("input")  # noqa: E731
    expect(pick("SL-1")).to_be_checked()
    pick("SL-2").check()
    title = p.locator(".inv-form .section-label").first
    expect(title).to_have_text("Koondarve: 2 saatelehte")
    expect(p.locator(".inv-line")).to_have_count(2)
    expect(p.locator("#inv-freight")).to_have_value("5,00")                 # both notes' own
    second = p.locator(".inv-note-goods[aria-label='Saateleht SL-2']")
    second.locator(".inv-net").fill("60,00")
    pick("SL-2").uncheck()                                                  # a wrong click loses nothing
    expect(title).to_have_text("Arve saatelehele SL-1")
    expect(p.locator(".inv-line")).to_have_count(1)
    pick("SL-2").check()
    expect(second.locator(".inv-net")).to_have_value("60,00")
    p.locator(".inv-line .inv-net").first.press("Enter")                    # on to the goods of the next note
    expect(second.locator(".inv-net")).to_be_focused()
    p.fill("#inv-paper", "115,00")
    expect(p.locator("#inv-fits")).to_contain_text("Klapib")
    assert p.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth") == 0
    if os.environ.get("AXAR_SHOTS"):
        p.wait_for_timeout(300)
        p.screenshot(path=f"{os.environ['AXAR_SHOTS']}/koond-{width}.png", full_page=True)
    p.click("#inv-save")
    expect(p.locator(".inv-form .dialog-error")).to_contain_text("number")
    p.fill("#inv-no", "KOOND-1")
    p.click("#inv-save")
    expect(row(p, "KOOND-1")).to_contain_text("arve saatelehtedele SL-1, SL-2")
    expect(row(p, "SL-2")).to_contain_text("saateleht · arve KOOND-1")

    row(p, "KOOND-1").locator(".inv-edit").click()                          # corrected: the third note was on it too
    expect(second.locator(".inv-net")).to_have_value("60,00")
    pick("SL-3").check()
    expect(p.locator(".inv-line")).to_have_count(3)
    expect(p.locator("#inv-freight")).to_have_value("5,00")                 # what the paper said stays
    p.click("#inv-save")
    expect(row(p, "KOOND-1")).to_contain_text("SL-1, SL-2, SL-3")
    row(p, "KOOND-1").locator(".inv-post").click()
    expect(row(p, "KOOND-1")).to_contain_text("Kinnitatud")
    assert balance(p.srv) == (30 * KG, 16_500)                              # 50 + 60 + 50 + 5 freight; nothing came twice


def test_goods_already_in_stock_are_not_written_down_again(page):  # noqa: F811
    p = page
    open_inventory(p)
    in_stock(p, "SL-1", "50,00")
    p.click("#new-invoice")
    expect(p.locator("#inv-came")).to_be_empty()
    p.fill("#inv-no", "A-7")
    sup = get(p.srv, "suppliers")[0]
    p.select_option("#inv-supplier", str(sup["id"]))
    expect(p.locator("#inv-came")).to_contain_text("arve puudub: SL-1")
    p.click("#inv-for-notes")
    expect(p.locator(".inv-form .section-label").first).to_have_text("Arve saatelehele SL-1")
    expect(p.locator("#inv-no")).to_have_value("A-7")
    expect(p.locator("#inv-notes")).to_have_count(0)                        # one note: nothing to choose
    p.locator(".inv-line .inv-net").fill("55,00")
    p.click("#inv-save")
    row(p, "A-7").locator(".inv-post").click()
    expect(row(p, "A-7")).to_contain_text("Kinnitatud")
    assert balance(p.srv) == (10 * KG, 5_500)


def test_no_note_left_ticked_is_told(page):  # noqa: F811
    p = page
    open_inventory(p)
    in_stock(p, "SL-1", "50,00")
    in_stock(p, "SL-2", "50,00")
    row(p, "SL-1").locator(".inv-from-note").click()
    p.locator("#inv-notes input:checked").uncheck()
    p.fill("#inv-no", "A-1")
    p.click("#inv-save")
    expect(p.locator(".inv-form .dialog-error")).to_have_text("Vali vähemalt üks saateleht.")
    assert not [d for d in httpx.get(f"{p.srv.base}/api/v1/inventory/documents", headers=MGR).json() if d["doc_type"] == "invoice"]
