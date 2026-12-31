"""Combos (owner 30.12, docs/KOMPLEKTID_K6.md) at the till: one press or a choice, one card in the basket, the kitchen,
the payment, the split and the end of a combo. Demo: Päevasupp 5,90, Kohv 2,50, Võileib 4,99, Mineraalvesi 0,5 l 1,80.
Lõuna = supp + kohv 7,20 (1,20 less than 8,40). Amps = võileib + kohv or vesi 5,99."""

import os

import httpx
import pytest
from playwright.sync_api import expect
from test_bill_discount_ui import start
from test_cashier_ui import add, wait_quote
from test_extras_ui import dish, fits, second

SHOTS = os.environ.get("SHOTS")
FIRST = {"X-Tenant-ID": "demo", "X-Cashier-ID": "jaan", "X-Role": "manager"}


def shot(p, name):
    if SHOTS:
        p.screenshot(path=f"{SHOTS}/{name}.png")


def make(srv, name, cents, *parts, **kw):
    """``parts``: (name, products). Proposed by one person, approved by another."""
    body = {"name": name, "price_cents": cents, "parts": [{"name": n, "products": [dish(srv, x)["id"] for x in goods]} for n, goods in parts]}
    combo = kw.get("combo")
    r = httpx.request("PUT" if combo else "POST", f"{srv.base}/api/v1/catalog/combos{f'/{combo}' if combo else ''}", json=body, headers=FIRST, timeout=5)
    assert r.status_code in (200, 201), r.text
    second(srv, "POST", f"/api/v1/catalog/combos/versions/{r.json()['version_id']}/approve", {})
    return r.json()["combo_id"]


@pytest.fixture
def lunch(server):
    return make(server, "Lõuna", 720, ("Supp", ["Päevasupp"]), ("Jook", ["Kohv"]))


@pytest.fixture
def snack(server):
    return make(server, "Amps", 599, ("", ["Võileib"]), ("Jook", ["Kohv", "Mineraalvesi 0,5 l"]))


def card(p, name):
    return p.locator("#basket-items .combo-card", has=p.locator(".combo-head .cart-name", has_text=name))


def tap(p, name):
    p.locator("#product-grid .product.combo", has_text=name).click()


def total(p, text):
    wait_quote(p)
    expect(p.locator("#subtotal")).to_have_text(text)


def pay_cash(p):
    wait_quote(p)
    p.evaluate("document.querySelector('#pay-button').click()")
    p.click("#confirm-payment")
    expect(p.locator("#receipt")).to_contain_text("KOKKU")


@pytest.mark.parametrize("size", [(390, 844), (1024, 768), (1366, 768)])
def test_one_press_and_a_choice_then_paid_and_cooked(browser, server, lunch, snack, size):
    p = start(browser, server, size)
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    tap(p, "Lõuna")
    total(p, "7,20 €")
    expect(card(p, "Lõuna").locator(".combo-head .cart-detail")).to_have_text("Komplekt · võit 1,20 €")
    tap(p, "Lõuna")                                                     # the second guest has the same: one card, two of it
    expect(card(p, "Lõuna").locator(".qty-count")).to_have_text("2")
    add(p, "Kohv")                                                      # a coffee beside them is not the combo's
    total(p, "16,90 €")
    expect(card(p, "Lõuna").locator(".combo-head .cart-price")).to_have_text("14,40 €")
    tap(p, "Amps")
    box = p.locator("#modal")
    expect(box).to_contain_text("Komplektis on Võileib")
    expect(box.locator(".variant-option")).to_have_count(2)
    shot(p, f"combo_choice_{size[0]}")
    box.locator(".variant-option", has_text="Mineraalvesi").dblclick()  # a hasty hand gets one combo
    expect(p.locator("#modal")).to_be_hidden()
    total(p, "22,89 €")                                                 # 14,40 + 2,50 + 5,99
    expect(card(p, "Amps").locator(".qty-count")).to_have_text("1")
    shot(p, f"combo_basket_{size[0]}")
    fits(p)
    for b in p.locator(".combo-card button").all():
        assert b.bounding_box()["height"] >= (40 if "qty-btn" in b.get_attribute("class") else 48), b.inner_text()
    p.reload()
    total(p, "22,89 €")                                                 # the tab keeps them
    expect(card(p, "Lõuna").locator(".qty-count")).to_have_text("2")
    pay_cash(p)
    text = p.locator("#receipt").inner_text()
    assert text.count("Komplekt Lõuna") == 2 and text.count("Komplekt Amps") == 2 and "Soodustus" not in text
    sale = server.api("/api/v1/sales")[-1]
    assert sale["total_cents"] == 2289
    p.click("#next-customer")
    p.click('[data-mode="kitchen"]')
    expect(p.locator("#kds-grid .combo-tag").first).to_have_text("Lõuna")
    shot(p, f"combo_kitchen_{size[0]}")
    assert errors == [], errors
    p.close()


def test_the_end_of_a_combo_is_said_before_and_the_parts_stay(browser, server, lunch):
    p = start(browser, server)
    add(p, "Kohv"); tap(p, "Lõuna")
    total(p, "9,70 €")
    card(p, "Lõuna").locator(".combo-end").click()
    expect(p.locator("#modal")).to_contain_text("summa kasvab 1,20 €")
    shot(p, "combo_end")
    p.keyboard.press("Escape")
    expect(card(p, "Lõuna")).to_have_count(1)
    card(p, "Lõuna").locator(".combo-end").click(); p.click("#combo-end")
    expect(p.locator(".combo-card")).to_have_count(0)
    total(p, "10,90 €")
    expect(p.locator('#basket-items .cart-row:has-text("Kohv") .qty-count')).to_have_text("2")     # it joined the coffee that was there
    tap(p, "Lõuna"); card(p, "Lõuna").locator('[aria-label="Vähenda: komplekt Lõuna"]').click()
    expect(p.locator(".combo-card")).to_have_count(0)
    total(p, "10,90 €")
    p.close()


def test_a_note_for_one_of_two(browser, server, lunch):
    p = start(browser, server)
    tap(p, "Lõuna"); tap(p, "Lõuna")
    card(p, "Lõuna").locator('[aria-label="Märkus köögile: Päevasupp"]').click()
    p.fill("#note-input", "ilma hapukooreta"); p.click("#note-one")
    expect(card(p, "Lõuna")).to_have_count(2)
    expect(p.locator(".combo-card .cart-note")).to_have_text("↳ ilma hapukooreta")
    total(p, "14,40 €")
    tap(p, "Lõuna")                                                     # the next one is the plain kind
    expect(p.locator(".combo-card:not(:has(.cart-note)) .qty-count")).to_have_text("2")
    total(p, "21,60 €")
    p.click("#card-button")
    expect(p.locator("#bill-total")).to_have_text("21,60 €")
    p.click("#bill-confirm")
    expect(p.locator("#receipt")).to_contain_text("Komplekt Lõuna")
    p.close()


def test_a_discount_goes_past_a_combo(browser, server, lunch):
    p = start(browser, server)
    tap(p, "Lõuna"); wait_quote(p)
    expect(p.locator("#bill-discount")).to_be_disabled()                # a combo alone has nothing to put down
    add(p, "Võileib")
    total(p, "12,19 €")
    p.click("#bill-discount")
    expect(p.locator(".discount-for")).to_have_count(0)                 # one line to choose is no choice
    p.click('[data-pct="20"]'); p.click('[data-reason="STAFF"]'); p.click("#discount-save")
    expect(p.locator("#modal")).to_be_hidden()
    total(p, "11,19 €")                                                 # 7,20 + 3,99
    expect(p.locator(".combo-card .cart-discount")).to_have_count(0)
    pay_cash(p)
    assert server.api("/api/v1/sales")[-1]["total_cents"] == 1119
    p.close()


def test_a_parked_combo_and_a_changed_one(browser, server, lunch):
    p = start(browser, server)
    tap(p, "Lõuna"); wait_quote(p)
    p.click("#park-button")
    expect(p.locator(".combo-card")).to_have_count(0)
    p.click("#parked-button")
    total(p, "7,20 €")
    make(server, "Lõuna", 750, ("", ["Päevasupp"]), ("", ["Kohv"]), combo=lunch)
    total(p, "7,50 €")                                                  # the counter always sells at the price of now
    make(server, "Lõuna", 650, ("", ["Võileib"]), ("", ["Kohv"]), combo=lunch)
    expect(p.locator("#sold-out-note")).to_contain_text("Komplekt „Lõuna“ on muutunud")
    expect(p.locator(".combo-card")).to_have_count(0)
    total(p, "8,40 €")
    shot(p, "combo_gone")
    add(p, "Kohv")
    expect(p.locator("#sold-out-note")).to_be_hidden()
    p.close()


def test_sold_out_soup_greys_the_combo_and_a_choice(browser, server, lunch, snack):
    p = start(browser, server)
    for name in ("Päevasupp", "Mineraalvesi 0,5 l"):
        p.click("#sold-out-mode")
        expect(p.locator(".product.combo")).to_have_count(0)
        p.locator('#product-grid .product[data-product]', has_text=name).click()
        p.click("#sold-out-mode")
    expect(p.locator(".product.combo", has_text="Lõuna")).to_contain_text("OTSAS")
    tap(p, "Lõuna")
    expect(p.locator("#sold-out-note")).to_contain_text("Päevasupp on otsas")
    expect(p.locator("#basket-items .cart-row")).to_have_count(0)
    tap(p, "Amps")
    expect(p.locator("#modal .variant-option", has_text="Mineraalvesi")).to_be_disabled()
    p.locator("#modal .variant-option", has_text="Kohv").click()
    total(p, "5,99 €")
    p.close()


def test_an_open_window_of_choices_learns_that_something_ran_out(browser, server, snack):
    """The answer to the mark comes after the window was opened; then somebody else marks at another till, and takes it back."""
    p = start(browser, server)
    p.evaluate("""() => { const f = window.fetch; window.fetch = async (...x) => { const r = await f(...x);
        if (String(x[0]).includes('/sold-out')) await new Promise((k) => { window.letGo = k; }); return r; }; }""")
    p.click("#sold-out-mode")
    p.locator('#product-grid .product[data-product]', has_text="Mineraalvesi 0,5 l").click()
    p.wait_for_function("Boolean(window.letGo)")
    p.click("#sold-out-mode")
    tap(p, "Amps")
    water = p.locator("#modal .variant-option", has_text="Mineraalvesi")
    expect(water).to_be_enabled()                                       # not known yet
    p.evaluate("window.letGo()")
    expect(water).to_be_disabled()
    expect(water).to_contain_text("OTSAS")
    till = next(x["id"] for x in second(server, "GET", "/api/v1/registers"))
    coffee = p.locator("#modal .variant-option", has_text="Kohv")
    for out in (True, False):
        second(server, "PUT", f"/api/v1/registers/{till}/sold-out", {"product_id": dish(server, "Kohv")["id"], "sold_out": out})
        expect(coffee).to_be_disabled(timeout=15000) if out else expect(coffee).to_be_enabled(timeout=15000)
    coffee.click()
    total(p, "5,99 €")
    p.close()


def test_a_table_bill_whole_way(browser, server, lunch, snack):
    """Two guests: the kitchen gets the soup, one combo is split off with all its parts, another ends by a void."""
    p = start(browser, server, (1024, 768))
    p.click('[data-mode="tables"]')
    p.locator("#table-grid .table-card", has_text="Laud 01").click()
    expect(p.locator("#basket-title")).to_contain_text("Laud 01")
    tap(p, "Lõuna"); expect(card(p, "Lõuna")).to_have_count(1)
    tap(p, "Lõuna"); expect(card(p, "Lõuna").locator(".qty-count")).to_have_text("2")
    add(p, "Võileib")
    total(p, "19,39 €")                                                 # 14,40 + 4,99
    p.click("#send-button")
    expect(p.locator("#send-button")).to_contain_text("saadetud")
    expect(card(p, "Lõuna").locator('[aria-label="Vähenda: komplekt Lõuna"]')).to_be_disabled()
    shot(p, "combo_table_1024")
    p.click("#split-button")
    p.click('[data-how="items"]')
    row = p.locator("#split-pick li", has_text="Komplekt Lõuna")
    expect(row).to_have_count(1)
    row.locator(".pick").click()
    expect(p.locator("#pick-part")).to_have_text("7,20 €")
    expect(p.locator("#pick-left")).to_have_text("12,19 €")
    shot(p, "combo_split_1024")
    p.click("#close-modal")
    card(p, "Lõuna").locator('[data-void]').first.click()
    expect(p.locator("#modal")).to_contain_text("Komplekt Lõuna lõpeb")
    p.click("#close-modal")
    tap(p, "Lõuna"); expect(card(p, "Lõuna").locator(".qty-count")).to_have_text("3")
    card(p, "Lõuna").locator(".combo-end").click(); p.click("#combo-end")
    expect(p.locator(".combo-card")).to_have_count(0)
    total(p, "30,19 €")                                                 # 3 × 8,40 + 4,99
    tap(p, "Lõuna")                                                     # a new one after an ended one
    expect(card(p, "Lõuna")).to_have_count(1)
    total(p, "37,39 €")
    p.close()
