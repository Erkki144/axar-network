"""Goods went back to the supplier: what is owed waits, and the credit note settles it."""

from __future__ import annotations

import os

import pytest
from playwright.sync_api import expect

from test_collective_invoice_ui import in_stock
from test_delivery_note_ui import KG, balance, row
from test_inventory_ui import open_inventory, page  # noqa: F401  (fixture)


@pytest.mark.parametrize("width", [1280, 390])
def test_from_the_return_to_the_credit_note(page, width):  # noqa: F811
    p = page
    open_inventory(p)
    in_stock(p, "SL-1", "50,00")
    expect(p.locator("#inv-credits")).to_have_text("Tarnija võlgneb")
    p.set_viewport_size({"width": width, "height": 844})
    for n, qty in (("T-1", "2"), ("T-2", "1")):
        row(p, "SL-1").locator(".inv-return").click()
        p.fill("#ret-qty", qty)
        p.fill("#ret-no", n)
        p.click("#ret-save")
        expect(p.locator(f"tr[data-return='{n}']")).to_be_visible()
    expect(p.locator("#inv-credits")).to_contain_text("15,00")
    p.click("#inv-credits")
    thing = lambda n: p.locator(".cr-thing", has_text=n)  # noqa: E731
    expect(thing("T-1").locator(".cr-net")).to_have_value("10,00")
    p.fill("#cr-no", "KR-1")
    p.click("#cr-save")
    expect(p.locator("#cr-form .dialog-error")).to_contain_text("Linnuta vähemalt üks")
    thing("T-1").locator("input[type=checkbox]").check()
    expect(p.locator("#cr-form .dialog-error")).to_be_empty()
    thing("T-1").locator(".cr-net").fill("9,50")
    expect(p.locator("#cr-total")).to_contain_text("9,50")
    assert p.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth") == 0
    if os.environ.get("AXAR_SHOTS"):
        p.screenshot(path=f"{os.environ['AXAR_SHOTS']}/kreedit-{width}.png", full_page=True)
    p.click("#cr-save")
    expect(p.locator("#cr-said")).to_contain_text("KR-1 on salvestatud")
    note = p.locator("tr[data-credit='KR-1']").first
    expect(note).to_contain_text("9,50")
    expect(note).to_contain_text("0,50")                                    # less than was owed: it is said
    expect(p.locator(".cr-thing")).to_have_count(1)
    if os.environ.get("AXAR_SHOTS"):
        p.screenshot(path=f"{os.environ['AXAR_SHOTS']}/kreedit2-{width}.png", full_page=True)
    p.once("dialog", lambda d: d.accept())
    note.locator(".cr-undo").click()
    expect(p.locator("tr[data-credit='KR-1']").first).to_contain_text("Tühistatud")
    expect(p.locator(".cr-thing")).to_have_count(2)
    assert balance(p.srv) == (7 * KG, 3_500)                                # only the returns moved stock


@pytest.mark.parametrize("width", [1280, 390])
def test_a_price_put_down_later_changes_the_cost(page, width):  # noqa: F811
    p = page
    open_inventory(p)
    in_stock(p, "SL-1", "50,00")
    row(p, "SL-1").locator(".inv-from-note").click()
    p.fill("#inv-no", "A-1")
    p.click("#inv-save")
    row(p, "A-1").locator(".inv-post").click()
    expect(row(p, "A-1")).to_contain_text("Kinnitatud")
    before = balance(p.srv)
    p.set_viewport_size({"width": width, "height": 844})
    p.click("#inv-credits")
    expect(p.locator("body")).to_contain_text("Ükski tarnija ei võlgne midagi")
    said = p.locator("#cr-form .dialog-error")
    p.fill("#cr-no", "KR-7")
    p.click("#cr-save")
    expect(said).to_contain_text("või lisa allahindlus")
    p.click("#cr-discount")
    off = p.locator(".cr-off")
    expect(off.locator(".cr-doc")).to_be_focused()
    expect(off.locator(".cr-doc option:checked")).to_contain_text("A-1")
    expect(off.locator(".cr-item option:checked")).to_contain_text("50,00")
    p.click("#cr-discount")                                                 # one too many
    expect(off).to_have_count(2)
    off.nth(1).get_by_role("button", name="Eemalda").click()
    expect(off).to_have_count(1)
    off.locator(".cr-net").fill("60,00")
    p.click("#cr-save")
    expect(said).to_contain_text("Allahindlus ei saa olla suurem")
    expect(p.locator("#cr-no")).to_have_value("KR-7")                       # what was typed stays
    off.locator(".cr-net").fill("5,00")
    expect(p.locator("#cr-total")).to_contain_text("5,00")
    assert p.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth") == 0
    if os.environ.get("AXAR_SHOTS"):
        p.wait_for_timeout(300)
        p.screenshot(path=f"{os.environ['AXAR_SHOTS']}/allahindlus-{width}.png", full_page=True)
    p.locator("#cr-save").dblclick()
    done = p.locator("tr[data-credit]")
    expect(done).to_have_count(1)
    expect(done).to_contain_text("Omahind: laos olev kaup")
    if os.environ.get("AXAR_SHOTS"):
        p.screenshot(path=f"{os.environ['AXAR_SHOTS']}/allahindlus-tehtud-{width}.png", full_page=True)
    after = balance(p.srv)
    assert after == (before[0], before[1] - 500)
    p.once("dialog", lambda d: d.accept())
    done.locator(".cr-undo").click()
    expect(done).to_contain_text("Tühistatud")
    assert balance(p.srv) == before
