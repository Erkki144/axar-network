"""F80: a barcode saved on the product card sells that product at the till.

A scanner is a keyboard that types the code and presses Enter. Before: the till did not know the codes at all, and
the Enter pressed whatever was in use: after a tap on coffee, scanning a pastry added another coffee.
"""

from __future__ import annotations

import time

import httpx
import pytest
from playwright.sync_api import expect

from test_cashier_ui import add, drawer_action, open_drawer, sales, wait_quote
from test_catalog_ui import second
from test_menu_stays_current_ui import at, mark_sold_out
from test_open_bill_price_ui import MANAGER, reprice
from test_sold_out_open_price_ui import tile

MODES = pytest.mark.parametrize("mode", ["express", "tables"])
COFFEE, SOUP, OAT = "4740000000017", "4740000000024", "4740000000031"


def office(srv, method, path, body):
    r = httpx.request(method, f"{srv.base}/api/v1/catalog/products{path}", json=body, headers=MANAGER, timeout=5)
    assert r.status_code in (200, 201), r.text
    return r.json()


def pid(srv, name):
    return next(p["id"] for p in srv.api("/api/v1/products") if p["name"] == name)


def give(srv, name, *codes):
    p = next(x for x in srv.api("/api/v1/products") if x["name"] == name)
    office(srv, "PUT", f"/{p['id']}", {"version": p["version"], "barcodes": list(codes)})


@pytest.fixture
def coded(server):
    give(server, "Kohv", COFFEE)
    give(server, "Päevasupp", SOUP)
    return server


@pytest.fixture
def till(coded, phone):
    phone.reload()
    phone.wait_for_selector("#product-grid .product")
    open_drawer(phone)
    return phone


def keys(page, text, gap_ms):
    """Types ``text`` and Enter with exactly this much time between the keys, however busy the test computer is."""
    cdp = page.context.new_cdp_session(page)
    at_s = time.time()
    for k in [*text, "Enter"]:
        char = "\r" if k == "Enter" else k
        code = {"windowsVirtualKeyCode": 13 if k == "Enter" else ord(k)} if k == "Enter" or k.isdigit() else {}
        cdp.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": k, "text": char, "timestamp": at_s, **code})
        cdp.send("Input.dispatchKeyEvent", {"type": "keyUp", "key": k, "timestamp": at_s + 0.001, **code})
        at_s += gap_ms / 1000
    cdp.detach()


def scan(page, code):
    """As a scanner does: hardly a pause between the keys, Enter last."""
    keys(page, code, 10)


def basket(page):
    """{name: quantity} the server priced."""
    wait_quote(page)
    return dict(page.locator("#basket-items .cart-row").evaluate_all(
        "rows => rows.map((r) => [r.querySelector('.cart-name').textContent, Number(r.querySelector('.qty-count').textContent)])"))


@MODES
def test_a_scan_adds_the_scanned_product_not_the_one_tapped_last(till, mode):
    at(till, mode)
    add(till, "Kohv")
    wait_quote(till)
    expect(tile(till, "Kohv")).to_be_focused()
    scan(till, SOUP)
    expect(till.locator("#basket-count")).to_have_text("2")
    assert basket(till) == {"Kohv": 1, "Päevasupp": 1}


@MODES
def test_quick_scans_are_all_counted_also_outside_the_chosen_category(till, mode):
    at(till, mode)
    till.locator("#category-bar button", has_text="Kohv").click()
    for code in (SOUP, COFFEE, SOUP, SOUP):
        scan(till, code)
    expect(till.locator("#basket-count")).to_have_text("4")
    assert basket(till) == {"Kohv": 1, "Päevasupp": 3}


@MODES
def test_an_unknown_code_sells_nothing_and_says_so(till, mode):
    at(till, mode)
    add(till, "Kohv")
    wait_quote(till)
    scan(till, "4749999999999")
    said = till.locator("#sold-out-note" if mode == "express" else "#order-message")
    expect(said).to_be_visible()
    expect(said).to_contain_text("4749999999999")
    assert basket(till) == {"Kohv": 1}
    scan(till, SOUP)                                                # the message goes when the next one is found
    expect(till.locator("#basket-count")).to_have_text("2")
    expect(said).to_be_hidden()


@MODES
def test_a_scan_into_the_search_field_works_and_the_next_one_replaces_it(till, mode):
    at(till, mode)
    till.locator("#product-search").focus()
    scan(till, SOUP)
    scan(till, COFFEE)
    scan(till, "4749999999999")
    scan(till, COFFEE)
    expect(till.locator("#basket-count")).to_have_text("3")
    assert basket(till) == {"Kohv": 2, "Päevasupp": 1}
    till.fill("#product-search", SOUP[:-1])                         # half a code shows the product, sells nothing
    expect(till.locator("#product-grid .product:visible")).to_have_count(1)
    till.keyboard.press("Enter")
    assert basket(till) == {"Kohv": 2, "Päevasupp": 1}


def test_a_scan_never_presses_pay_or_a_button_in_a_dialog(till, coded):
    add(till, "Kohv")
    wait_quote(till)
    till.locator("#pay-button").focus()
    scan(till, SOUP)
    expect(till.locator("#basket-count")).to_have_text("2")
    expect(till.locator("#modal")).to_be_hidden()
    wait_quote(till)
    till.click("#pay-button")
    till.fill("#tender-input", "50")
    till.locator("#confirm-payment").focus()
    scan(till, SOUP)
    till.wait_for_timeout(300)
    assert sales(coded) == []
    expect(till.locator("#basket-count")).to_have_text("2")         # nor changes the basket behind the dialog
    till.keyboard.press("Enter")                                    # a person's Enter still works
    expect(till.locator("#receipt")).to_be_visible()
    assert len(sales(coded)) == 1


def test_typing_by_hand_is_not_a_scan(till):
    """Slow keys, then Enter on the button in use: the button is pressed as before."""
    add(till, "Kohv")
    wait_quote(till)
    till.keyboard.type("47", delay=200)
    till.wait_for_timeout(200)
    till.keyboard.press("Enter")
    expect(till.locator("#basket-count")).to_have_text("2")
    assert basket(till) == {"Kohv": 2}


def test_no_table_chosen_and_sold_out_are_refused_with_a_reason(till, coded):
    mark_sold_out(coded, "Päevasupp")
    expect(tile(till, "Päevasupp")).to_contain_text("OTSAS")
    scan(till, SOUP)
    expect(till.locator("#sold-out-note")).to_contain_text("Päevasupp on otsas")
    till.click("#sold-out-mode")
    scan(till, SOUP)                                                # marking is by touch: a scan changes no mark
    expect(till.locator("#sold-out-note")).to_contain_text("Lõpeta saadavuse muutmine")
    till.wait_for_timeout(300)
    here = coded.api("/api/v1/products", params={"register_id": coded.api("/api/v1/registers")[0]["id"]})
    assert next(p for p in here if p["name"] == "Päevasupp")["sold_out"] is True
    till.click('[data-mode="tables"]')
    scan(till, COFFEE)
    expect(till.locator("#order-message")).to_contain_text("Vali enne laud")


def test_a_variant_code_adds_the_variant_and_the_base_code_asks(till, coded):
    made = office(coded, "POST", f"/{pid(coded, 'Kohv')}/variants", {"label": "kaerapiim", "base_price_cents": 410})
    second(coded, "POST", f"/api/v1/pricing/prices/{made['price_draft']['id']}/approve", {})
    give(coded, made["product"]["name"], OAT)
    till.reload()
    till.wait_for_selector("#product-grid .product")
    scan(till, OAT)
    expect(till.locator("#basket-items .cart-row")).to_contain_text("kaerapiim")
    expect(till.locator("#modal")).to_be_hidden()
    wait_quote(till)
    expect(till.locator("#mini-total")).to_have_text("4,10 €")
    scan(till, COFFEE)
    expect(till.locator(".variant-option")).to_have_count(1)


def test_a_short_code_of_our_own_works_in_the_search_field_too(till, coded):
    give(coded, "Päevasupp", SOUP, "471")
    reprice(coded, "Päevasupp", 700)
    expect(tile(till, "Päevasupp")).to_contain_text("7,00 €")
    till.locator("#product-search").focus()
    scan(till, "471")
    expect(till.locator("#basket-count")).to_have_text("1")
    assert basket(till) == {"Päevasupp": 1}


def test_a_code_moved_in_the_office_reaches_the_open_till(till, coded):
    give(coded, "Kohv")
    give(coded, "Päevasupp", SOUP, COFFEE)
    reprice(coded, "Päevasupp", 700)
    expect(tile(till, "Päevasupp")).to_contain_text("7,00 €")
    scan(till, COFFEE)
    expect(till.locator("#basket-count")).to_have_text("1")
    assert basket(till) == {"Päevasupp": 1}


def test_a_code_that_is_also_another_products_sku_is_refused(till, coded):
    made = office(coded, "POST", "", {"sku": SOUP, "name": "Vana kirje", "base_price_cents": 100})
    second(coded, "POST", f"/api/v1/pricing/prices/{made['product']['pending'][0]['id']}/approve", {})
    expect(tile(till, "Vana kirje")).to_be_visible()
    scan(till, SOUP)
    expect(till.locator("#sold-out-note")).to_contain_text("sobib mitmele tootele")
    till.fill("#product-search", SOUP)
    till.keyboard.press("Enter")
    till.wait_for_timeout(300)
    expect(till.locator("#basket-count")).to_have_text("0")


# F84: a scan while a sum is being typed. Before: a short code became the sum, a long one left a field nobody can pay with.
OWN = "471"                                                         # our own short code: also a possible sum


def test_a_scan_does_not_change_the_cash_received(till, coded):
    add(till, "Kohv")
    wait_quote(till)
    till.click("#pay-button")
    till.fill("#tender-input", "10,00")
    change = till.locator("#change-preview").text_content()
    for code in (OWN, COFFEE):
        till.locator("#tender-input").select_text()
        scan(till, code)
        expect(till.locator("#tender-input")).to_have_value("10,00")
        expect(till.locator("#scan-note")).to_contain_text(code)
        expect(till.locator("#scan-note")).to_be_visible()
        expect(till.locator("#change-preview")).to_have_text(change)
        expect(till.locator("#confirm-payment")).to_be_enabled()
    till.locator("#tender-input").press("End")                      # behind what is already there
    scan(till, COFFEE)
    expect(till.locator("#tender-input")).to_have_value("10,00")
    assert sales(coded) == []
    till.click("#confirm-payment")
    expect(till.locator("#receipt")).to_be_visible()
    (sale,) = sales(coded)
    assert sale["tendered_cents"] == 1000
    assert sum(line["quantity"] for line in sale["lines"]) == 1


def test_a_scan_changes_neither_sum_of_a_split_bill(till, coded):
    at(till, "tables")
    add(till, "Kohv", 4)
    expect(till.locator("#basket-count")).to_have_text("4")
    wait_quote(till)
    till.click("#split-button")
    till.fill("#bill-amount", "5,00")
    till.fill("#bill-tendered", "20,00")
    expect(till.locator("#bill-change")).to_have_text("15,00 €")
    for field in ("#bill-amount", "#bill-tendered"):
        for code in (COFFEE, OWN):
            till.locator(field).select_text()
            scan(till, code)
            expect(till.locator("#scan-note")).to_contain_text(code)
            expect(till.locator("#bill-amount")).to_have_value("5,00")
            expect(till.locator("#bill-tendered")).to_have_value("20,00")   # the bill resets it when the amount changes
            expect(till.locator("#bill-change")).to_have_text("15,00 €")
    till.click("#bill-confirm")
    expect(till.locator("#bill-paid")).to_have_text("5,00 €")
    expect(till.locator("#bill-remaining")).to_have_text("5,00 €")


def test_a_scan_is_not_a_free_amount(till):
    """Its Enter would add 471,00 € to the basket."""
    tile(till, "Vaba summa").click()
    till.fill("#free-amount", "12,40")
    till.locator("#free-amount").select_text()
    scan(till, OWN)
    expect(till.locator("#scan-note")).to_contain_text(OWN)
    expect(till.locator("#free-amount")).to_have_value("12,40")
    expect(till.locator("#modal")).to_be_visible()
    expect(till.locator("#basket-count")).to_have_text("0")
    till.locator("#free-amount").press("Enter")                     # a person's Enter still adds it
    expect(till.locator("#modal")).to_be_hidden()
    wait_quote(till)
    expect(till.locator("#mini-total")).to_have_text("12,40 €")


def test_a_scan_is_not_counted_cash_nor_a_cash_movement(till):
    drawer_action(till, "cash-in")
    till.fill("#cash-move-amount", "30,00")
    till.locator("#cash-move-amount").select_text()
    scan(till, OWN)
    expect(till.locator("#scan-note")).to_contain_text(OWN)
    expect(till.locator("#cash-move-amount")).to_have_value("30,00")
    till.click("#close-modal")
    drawer_action(till, "menu-close-drawer")
    till.locator("#counted-input").focus()
    scan(till, COFFEE)
    expect(till.locator("#counted-input")).to_have_value("")
    till.fill("#counted-input", "50,00")
    expect(till.locator("#scan-note")).to_have_count(0)             # the message goes when a sum is typed
    till.click("#close-next")
    expect(till.locator("#confirm-close")).to_be_visible()


def test_a_sum_typed_by_hand_is_kept(till):
    """A quick typist: 80 ms between the keys, Enter included."""
    tile(till, "Vaba summa").click()
    till.locator("#free-amount").focus()
    keys(till, "12,40", 80)
    expect(till.locator("#modal")).to_be_hidden()
    wait_quote(till)
    expect(till.locator("#mini-total")).to_have_text("12,40 €")


def test_a_slow_scanner_is_still_known_by_the_length_of_the_code(till):
    tile(till, "Vaba summa").click()
    till.fill("#free-amount", "12,40")
    till.locator("#free-amount").select_text()
    keys(till, SOUP, 90)
    expect(till.locator("#scan-note")).to_contain_text(SOUP)
    expect(till.locator("#free-amount")).to_have_value("12,40")
