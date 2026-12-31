"""Button audit 13.12: the counter basket survives a reload of the till page.

Found: the counter (walk-in) basket lived in memory only, so an accidental refresh or a tablet
that reloads the page emptied a half-rung-up basket - the cashier had to ring it up again.
Table bills were never affected (they live on the server). Now this tab keeps the basket
(sessionStorage, like the staff session); a payment is still its own journal, and a paid basket
is cleared as before. A saved basket is put back only for the same register, only with known
products and sane quantities.
"""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import expect

from conftest import Server

from test_cashier_ui import add, open_drawer, wait_quote
from test_line_notes_ui import note
from test_sold_out_open_price_ui import tile

STORE = "axar.one.basket.v1"   # the sessionStorage entry name (not a secret)


@pytest.fixture
def server(tmp_path):
    """The live event stream needs the event worker (other tills' changes reach this one)."""
    srv = Server(tmp_path, {"AXAR_POS_INPROCESS_WORKER": "1"})
    yield srv
    srv.stop()


def lines(page):
    return page.locator("#basket-items .cart-row[data-product] .cart-name").all_inner_texts()


def test_basket_with_note_and_free_amount_survives_reload_and_pays_once(tablet, server):
    p = tablet
    open_drawer(p)
    add(p, "Võileib", 2); add(p, "Kohv")
    tile(p, "Vaba summa").click()
    p.fill("#free-amount", "3,40")
    p.click("#free-amount-add")
    note(p, "Võileib", chip="ilma sibulata")
    wait_quote(p)
    before = (lines(p), p.locator("#total").inner_text(), p.locator("#basket-count").inner_text())

    p.reload()
    p.wait_for_selector("#product-grid .product")
    wait_quote(p)                                              # amounts come from the server again
    # A late first word of the live stream reads the prices again and drops the sum until the server has counted anew.
    expect(p.locator("#total")).to_have_text(before[1])
    assert (lines(p), p.locator("#basket-count").inner_text()) == (before[0], before[2])
    expect(p.locator(".cart-note")).to_have_text("↳ ilma sibulata")
    line = p.locator("#basket-items .cart-row", has_text="Vaba summa")
    expect(line.locator(".cart-detail")).to_have_text("vaba summa")
    expect(line.locator(".cart-price")).to_have_text("3,40 €")
    expect(p.locator("#announcer")).to_contain_text("Ostukorv taastati (3 toodet).")

    p.click("#pay-button"); p.fill("#tender-input", "50,00"); p.click("#confirm-payment")
    expect(p.locator("#order-number")).to_be_visible()
    sales = server.api("/api/v1/sales")
    assert len(sales) == 1
    t = server.api("/api/v1/kitchen/tickets")
    assert [ln["note"] for ln in t[0]["lines"] if ln["note"]] == ["ilma sibulata"]
    p.click("#next-customer")

    p.reload()                                                 # a paid basket is not brought back
    p.wait_for_selector("#product-grid .product")
    expect(p.locator("#basket-count")).to_have_text("0")
    assert p.evaluate(f"sessionStorage.getItem('{STORE}')") is None
    assert len(server.api("/api/v1/sales")) == 1


def test_only_this_registers_sane_basket_is_put_back(tablet, server):
    p = tablet
    open_drawer(p)
    add(p, "Kohv", 2)
    wait_quote(p)
    saved = json.loads(p.evaluate(f"sessionStorage.getItem('{STORE}')"))
    kohv = next(x["id"] for x in server.api("/api/v1/products") if x["sku"] == "KOHV")
    assert saved["registerId"] == server.api("/api/v1/registers")[0]["id"] and saved["qty"] == {str(kohv): 2}

    def reload_with(rec):
        # Written as the page goes away: the till itself saves the basket whenever the menu or its sums are read again,
        # and a record written before that was replaced by the good one (1 of 3 runs on a busy machine).
        p.evaluate("([k, v]) => addEventListener('pagehide', () => sessionStorage.setItem(k, v))",
                   [STORE, json.dumps(rec) if not isinstance(rec, str) else rec])
        p.reload()
        p.wait_for_selector("#product-grid .product")

    # Unknown product and an impossible quantity are dropped; the valid line stays.
    reload_with({**saved, "qty": {str(kohv): 3, "999999": 1, str(kohv + 1): 5000}})
    expect(p.locator("#basket-count")).to_have_text("3")
    assert lines(p) == ["Kohv"]
    # The restored basket asks the server for its sums and saves itself again when they come back;
    # wait for that, or (on a slow machine) it lands after the next record is written and replaces it.
    wait_quote(p)
    for bad in ({**saved, "registerId": saved["registerId"] + 1000},          # another register's basket
                {**saved, "at": saved["at"] - 13 * 3600 * 1000},              # older than 12 h
                {**saved, "v": 2},                                             # unknown format
                "{not json"):
        reload_with(bad)
        expect(p.locator("#basket-count")).to_have_text("0")


def test_another_tab_does_not_get_the_basket(tablet, server):
    p = tablet
    open_drawer(p)
    add(p, "Kohv")
    wait_quote(p)
    other = p.context.new_page()
    other.goto(f"{server.base}/one/")
    other.wait_for_selector("#product-grid .product")
    expect(other.locator("#basket-count")).to_have_text("0")
    other.close()


def test_a_catalog_change_from_another_till_does_not_stall_the_basket(tablet, server):
    """Found on the way: re-reading the products (sold-out marks of another till, on entering the
    counter screen or on a live catalog event) dropped the server quote without asking again - the
    basket waited on "Arvutan serveris…" with Pay disabled until the cashier changed it."""
    import httpx

    from conftest import HEADERS
    p = tablet
    open_drawer(p)
    add(p, "Kohv")
    wait_quote(p)
    reg = server.api("/api/v1/registers")[0]["id"]
    sai = next(x["id"] for x in server.api("/api/v1/products") if x["name"] == "Kaneelisaiake")
    r = httpx.put(f"{server.base}/api/v1/registers/{reg}/sold-out", json={"product_id": sai, "sold_out": True},
                  headers=HEADERS, timeout=5)
    assert r.status_code == 200, r.text
    p.click('[data-mode="express"]')                         # the counter screen re-reads sold-out marks
    expect(tile(p, "Kaneelisaiake")).to_have_class("product sold-out")
    wait_quote(p)
    expect(p.locator("#pay-button")).to_be_enabled()
