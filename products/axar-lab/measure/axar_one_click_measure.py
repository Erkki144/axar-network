"""AXAR LAB measurement (not part of the suite): taps and typed fields per
scenario on AXAR ONE main, for the comparison with the Base44 LAB prototype.
Setup (drawer opening) is not counted. Writes $AXAR_MEASURE_OUT."""
import json, os
from playwright.sync_api import expect
from test_cashier_ui import add, open_drawer, wait_quote

COUNT = "window.__clicks=0; if(!window.__hooked){window.__hooked=1; document.addEventListener('click', e => { if (e.isTrusted) window.__clicks++; }, true);}"
OUT = os.environ["AXAR_MEASURE_OUT"]
res = {}

def start(p):
    p.evaluate(COUNT)

def done(p, name, typed=0):
    res[name] = {"taps": p.evaluate("window.__clicks"), "typed_fields": typed}
    p.screenshot(path=os.path.join(os.path.dirname(OUT), f"axar-{name}.png"))
    json.dump(res, open(OUT, "w"), indent=1)

def test_s1_counter_card(tablet, server):
    open_drawer(tablet); start(tablet)
    add(tablet, "Kohv"); add(tablet, "Võileib"); wait_quote(tablet)
    tablet.click("#card-button"); tablet.click("#bill-confirm")
    expect(tablet.locator("#receipt")).to_be_visible()
    done(tablet, "s1_counter_card")

def test_s2_table_two_guests_separately(tablet, server):
    open_drawer(tablet); start(tablet)
    tablet.click('[data-mode="tables"]')
    tablet.locator("#table-grid .table-card", has_text="Laud 01").click()
    add(tablet, "Päevasupp", 2); add(tablet, "Mineraalvesi 0,5 l"); wait_quote(tablet)
    tablet.click("#send-button")
    expect(tablet.locator("#send-button")).to_contain_text("kööki saadetud")
    tablet.click("#table-move-button")
    tablet.click('#modal-content [data-move-mode="split"]')
    tablet.locator('#modal-content .split-items [data-product="Päevasupp"] button[aria-label^="Rohkem"]').click()
    tablet.locator('#modal-content .table-card', has_text="Laud 02").click()
    tablet.click("#table-move-confirm")
    expect(tablet.locator("#order-message")).to_contain_text("tõsteti")
    wait_quote(tablet)
    tablet.click("#card-button"); tablet.click("#bill-confirm")
    expect(tablet.locator("#receipt")).to_be_visible()
    tablet.click("#next-customer")                       # close the receipt (a real tap)
    tablet.click('[data-mode="tables"]')
    tablet.locator("#table-grid .table-card", has_text="Laud 02").click()
    wait_quote(tablet)
    tablet.click("#card-button"); tablet.click("#bill-confirm")
    expect(tablet.locator("#receipt")).to_be_visible()
    done(tablet, "s2_table_two_guests")

def test_s3_note_to_kitchen(tablet, server):
    open_drawer(tablet); start(tablet)
    tablet.click('[data-mode="tables"]')
    tablet.locator("#table-grid .table-card", has_text="Laud 01").click()
    add(tablet, "Päevasupp")
    tablet.locator('#basket-items .cart-row:has-text("Päevasupp") .note-btn').click()
    tablet.locator(".note-chips button").first.click()
    tablet.click("#note-save")
    tablet.click("#send-button")
    expect(tablet.locator("#send-button")).to_contain_text("kööki saadetud")
    done(tablet, "s3_note_to_kitchen")
