"""What a walk over the till found (29.12): a name that hid the receipts, a cut status, an empty screen, icons on a second line."""
import pytest
from playwright.sync_api import expect
from test_cashier_ui import add, open_drawer, wait_quote

FITS = "e => { const r = e.getBoundingClientRect(); return e.scrollWidth <= e.clientWidth + 1 && r.left >= 0 && r.right <= innerWidth && r.width > 0; }"


@pytest.mark.parametrize("width,height", [(1366, 768), (1024, 768), (390, 844), (360, 740)])
def test_the_names_and_the_status_are_whole_and_receipts_are_named_in_the_menu(browser, server, width, height):
    p = browser.new_context(viewport={"width": width, "height": height}).new_page()
    p.goto(f"{server.base}/one/")
    p.wait_for_selector("#product-grid .product")
    receipts = p.get_by_role("button", name="Tehingud ja vahetus")
    expect(receipts).to_be_visible()
    menu = p.locator(".nav-items .nav-item:visible")
    boxes = [b.bounding_box() for b in menu.all()]
    for b, one in zip(boxes, menu.all()):
        assert one.locator("small").evaluate("e => e.scrollWidth <= e.parentElement.clientWidth + 1"), one.inner_text()
        assert b["x"] >= 0 and b["x"] + b["width"] <= width + 1 and b["y"] + b["height"] <= height + 1, b
    open_drawer(p)
    add(p, "Kohv")
    wait_quote(p)
    status = p.locator("#net-status")
    if status.is_visible():
        expect(status).to_contain_text("Ühendatud")
        assert status.evaluate(FITS), status.evaluate("e => [e.scrollWidth, e.clientWidth, e.getBoundingClientRect().right, innerWidth]")
        assert status.evaluate("e => { const r = e.getBoundingClientRect(); const t = document.elementFromPoint(r.right - 4, r.top + r.height / 2); return t === e || e.contains(t); }")
    for b in p.locator(".tender-buttons .tender-btn:visible").all():     # "Sularaha €" is one line
        assert b.evaluate("e => { const r = document.createRange(); r.selectNodeContents(e); return new Set([...r.getClientRects()].filter(x => x.width > 0).map(x => Math.round((x.top + x.bottom) / 24))).size; }") == 1, b.inner_text()
        assert b.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
    receipts.click()
    expect(p.locator("#find-receipt, #receipt-lookup, #sales-list").first).to_be_visible()
    p.locator('[data-mode="pickup"]').click()
    expect(p.locator(".pickup-col")).to_have_count(2)
    if width < 700:                                                       # both lists on one phone screen while they are short
        # measured in one step: the screen draws itself again when a new list arrives
        low = p.evaluate("() => [...document.querySelectorAll('.pickup-col')].at(-1).getBoundingClientRect().bottom")
        assert 0 < low < height - 74, low
