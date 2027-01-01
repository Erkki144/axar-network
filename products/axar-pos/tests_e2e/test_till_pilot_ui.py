"""The pilot of the till (#417, P4): what no other test does as a whole. A sale without touching the mouse, every dialog
measured on every screen, a long order with the payment in sight, and the owner's table with two bills (7,70 and 8,40)."""

import os
import uuid

import httpx
import pytest
from playwright.sync_api import expect

from conftest import HEADERS
from test_bills_of_a_table_ui import pick
from test_catalog_ui import second
from test_cashier_ui import add, open_drawer, wait_quote
from test_table_transfer_ui import card, open_table

SHOTS = os.environ.get("SHOTS")
SIZES = [(1024, 768), (1280, 800), (1920, 1080), (820, 1180), (390, 844)]

DIALOG = """() => {
  const box = document.querySelector('#modal .dialog'), at = box.getBoundingClientRect(), bad = [];
  if (at.left < -1 || at.right > innerWidth + 1 || at.top < -1 || at.bottom > innerHeight + 1) bad.push(`the dialog leaves the screen: ${Math.round(at.left)} ${Math.round(at.top)} ${Math.round(at.right)} ${Math.round(at.bottom)}`);
  if (box.scrollWidth > box.clientWidth + 1) bad.push('the dialog scrolls sideways');
  for (const e of box.querySelectorAll('button,a[href],input,select,textarea,summary')) {
    let b = e; if (e.matches('input[type=checkbox],input[type=radio]')) b = e.closest('label') || e;
    const r = b.getBoundingClientRect(); if (!r.width || getComputedStyle(e).visibility === 'hidden') continue;
    const say = e.id || (e.textContent || '').trim().slice(0, 30) || e.className;
    if (r.height < 43.5 || r.width < 43.5) bad.push(`small: ${say} ${Math.round(r.width)}x${Math.round(r.height)}`);
    if (!(e.getAttribute('aria-label') || e.textContent.trim() || e.title || (e.labels && e.labels[0]?.textContent.trim()) || e.getAttribute('aria-labelledby'))) bad.push(`no name: ${say}`);
    if (e.matches('button') && e.scrollWidth > e.clientWidth + 2) bad.push(`text cut: ${say}`);
    if (r.right > at.right + 1 || r.left < at.left - 1) bad.push(`outside the dialog: ${say}`);
  }
  return bad; }"""


def till(browser, server, size):
    p = browser.new_context(viewport={"width": size[0], "height": size[1]}).new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.goto(f"{server.base}/one/")
    p.wait_for_selector("#product-grid .product")
    return p


def look(p, name, bad):
    expect(p.locator("#modal")).to_be_visible()
    expect(p.locator("#modal .pay-state.busy")).to_have_count(0, timeout=15000)      # the dialog itself, not „Laadin arvet…“ before it
    p.wait_for_timeout(120)
    bad += [f"{name}: {x}" for x in p.evaluate(DIALOG)]
    bad += [f"{name}: says {x}" for x in ("server", "Server", "API", "päis") if x in p.locator("#modal").inner_text()]
    if SHOTS:
        p.screenshot(path=f"{SHOTS}/dialog_{p.viewport_size['width']}_{name}.png")


def takes_money(p, name, bad):
    """The button that takes the money is seen and hit without scrolling."""
    hit = p.evaluate("""() => { const b = document.querySelector('#bill-confirm, #confirm-payment, #split-pay'), r = b.getBoundingClientRect();
      return document.elementFromPoint(r.x + r.width / 2, r.bottom - 4) === b && document.elementFromPoint(r.x + r.width / 2, r.top + 4) === b; }""")
    bad += [] if hit else [f"{name}: the button that takes the money is out of sight"]
    for f in p.locator("#modal input:enabled").all():                                 # and it covers no field that is being filled
        f.focus()
        if not f.evaluate("(e) => { const r = e.getBoundingClientRect(); return document.elementFromPoint(r.x + r.width / 2, r.bottom - 6) === e; }"):
            bad.append(f"{name}: {f.get_attribute('id')} is filled under the button")


def shut(p):
    p.keyboard.press("Escape")
    expect(p.locator("#modal")).to_be_hidden()


def press(p, sel):
    p.evaluate("(s) => document.querySelector(s).click()", sel)


@pytest.mark.parametrize("size", SIZES)
def test_every_dialog_of_a_sale_fits_and_is_easy_to_hit(browser, server, size):
    p, bad = till(browser, server, size), []
    p.click("#open-drawer"); look(p, "open", bad); shut(p)
    open_drawer(p)
    p.click('#product-grid button[aria-label*="Vaba summa"]'); look(p, "free_sum", bad); shut(p)
    add(p, "Päevasupp"); add(p, "Kohv", 2)
    wait_quote(p)
    p.locator("#basket-items .cart-actions button", has_text="Märkus").first.evaluate("e => e.click()"); look(p, "note", bad); shut(p)
    for name, sel in (("discount", "#bill-discount"), ("cash", "#pay-button"), ("card", "#card-button"), ("parts", "#split-button")):
        press(p, sel); look(p, name, bad)
        if name != "discount":
            takes_money(p, name, bad)
        shut(p)
    p.click("#drawer-menu"); look(p, "shift", bad); shut(p)
    for a in ("cash-in", "cash-out", "x-report", "menu-close-drawer"):
        p.click("#drawer-menu"); p.click(f"#{a}"); look(p, a, bad)
        if a == "x-report":
            expect(p.locator("#x-print")).to_be_focused()
            assert p.evaluate("document.querySelector('#modal .dialog').scrollTop") == 0       # read from the beginning
        shut(p)
    p.click('[data-mode="tables"]')
    open_table(p, "Laud 01", ["Päevasupp", "Kohv", "Mineraalvesi 0,5 l"])
    for name, sel in (("table_cash", "#pay-button"), ("table_split", "#split-button"), ("bill", "#show-bill"), ("move", "#table-move-button")):
        press(p, sel); look(p, name, bad)
        if name.startswith("table"):
            takes_money(p, name, bad)
        if name == "table_split":
            for how in ("items", "even"):
                p.click(f'[data-how="{how}"]'); look(p, f"table_{how}", bad); takes_money(p, f"table_{how}", bad)
        shut(p)
    assert bad == []
    assert p.errors == []


def test_a_whole_sale_without_a_mouse(browser, server):
    """Tab, Enter and digits only: open the shift, choose, pay in cash, serve the next one."""
    p = till(browser, server, (1280, 800))
    here = lambda: p.evaluate("document.activeElement.id || document.activeElement.getAttribute('aria-label') || document.activeElement.textContent.trim()")  # noqa: E731

    def tab_to(want, limit=60):
        for _ in range(limit):
            if want in here():
                ring = p.evaluate("(() => { const c = getComputedStyle(document.activeElement); return c.outlineStyle !== 'none' && parseFloat(c.outlineWidth) >= 2; })()")
                assert ring, f"no visible focus on {want}"
                return
            p.keyboard.press("Tab")
        raise AssertionError(f"Tab never reached {want}; it stands on {here()}")

    tab_to("open-drawer"); p.keyboard.press("Enter")
    expect(p.locator("#float-input")).to_be_focused()
    p.keyboard.press("Control+a"); p.keyboard.type("50"); p.keyboard.press("Enter")
    assert here() == "confirm-open-drawer"; p.keyboard.press("Enter")                  # one Enter goes on, the next confirms
    expect(p.locator("#drawer-status")).to_contain_text("50,00")
    expect(p.locator("#modal")).to_be_hidden()
    tab_to("Õunamahl"); p.keyboard.press("Enter")
    wait_quote(p)
    assert "Õunamahl" in here()                                                       # the screen was drawn anew, the focus stays
    expect(p.locator("#subtotal")).to_have_text("2,71 €")
    expect(p.locator("#total")).to_have_text("2,70 €")
    tab_to("pay-button"); p.keyboard.press("Enter")
    expect(p.locator("#tender-input")).to_be_focused()
    p.keyboard.press("Control+a"); p.keyboard.type("5"); p.keyboard.press("Enter")
    assert here() == "confirm-payment" and server.api("/api/v1/sales") == []; p.keyboard.press("Enter")
    expect(p.locator("#change-due")).to_have_text("Tagasi 2,30 €")
    tab_to("next-customer"); p.keyboard.press("Enter")
    expect(p.locator("#modal")).to_be_hidden()
    expect(p.locator("#basket-count")).to_have_text("0")
    assert p.evaluate("document.activeElement !== document.body")
    assert [(s["total_cents"], s["cash_due_cents"]) for s in server.api("/api/v1/sales")] == [(271, 270)]
    assert p.errors == []


@pytest.mark.parametrize("size", SIZES)
def test_twenty_lines_and_the_payment_stays_in_sight(browser, server, size):
    for i in range(20):
        r = httpx.post(f"{server.base}/api/v1/catalog/products", headers=HEADERS, timeout=20,
                       json={"sku": f"LONG-{i:02}", "name": f"Pikk roog number {i + 1}", "base_price_cents": 100 + i})
        assert r.status_code == 201, r.text
        second(server, "POST", f"/api/v1/pricing/prices/{r.json()['price_draft']['id']}/approve", {})
    p = till(browser, server, size)
    open_drawer(p)
    for i in range(20):
        add(p, f"Pikk roog number {i + 1}")
    wait_quote(p)
    expect(p.locator("#basket-count")).to_have_text("20")
    phone = size[0] < 641
    pay = p.locator("#mini-pay") if phone else p.locator("#pay-button")
    expect(pay).to_be_in_viewport(ratio=1)
    if phone:
        p.click("#mini-view")
    last = p.locator("#basket-items .cart-row").last
    last.scroll_into_view_if_needed()
    expect(last).to_be_in_viewport()
    if not phone:
        expect(pay).to_be_in_viewport(ratio=1)                                         # only the lines move
        assert p.evaluate("document.scrollingElement.scrollTop") == 0
    expect(p.locator("#subtotal")).to_have_text("21,90 €")                             # 20 × 1,00 + 0,01 × (0 + … + 19)
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    if SHOTS:
        p.screenshot(path=f"{SHOTS}/long_{size[0]}.png")


def test_table_01_with_two_bills_and_an_answer_that_never_came(browser, server):
    """7,70 (soup and water) and 8,40 (soup and coffee): 3,40 of the second is paid in cash, the card answer is lost, 5,00 is
    neither taken as paid nor taken twice, and both bills are the same after a reload."""
    p = till(browser, server, (1024, 768))
    open_drawer(p)
    p.click('[data-mode="tables"]')
    open_table(p, "Laud 01", ["Päevasupp", "Mineraalvesi 0,5 l", "Päevasupp", "Kohv"])
    p.click("#split-button"); p.click('[data-how="items"]')
    pick(p, "Päevasupp"); pick(p, "Kohv")
    expect(p.locator("#pick-part")).to_have_text("8,40 €")
    expect(p.locator("#pick-left")).to_have_text("7,70 €")
    p.click("#split-pay")
    expect(p.locator("#bill-remaining")).to_have_text("8,40 €")
    p.click("#method-cash"); p.fill("#bill-amount", "3,40"); p.click("#bill-confirm")
    expect(p.locator("#bill-remaining")).to_have_text("5,00 €")

    def lose(route):
        route.fetch()                                                                 # the server took it, the answer is lost
        route.abort()

    p.route("**/api/v1/orders/*/payments", lose)
    p.click("#method-card"); p.click("#bill-confirm")
    expect(p.locator(".pay-state.unconfirmed")).to_be_visible()                       # not said to be paid
    p.unroute("**/api/v1/orders/*/payments")
    p.reload()
    expect(p.locator("#recovery")).to_contain_text("5,00 €")
    p.click("#recover-retry")                                                         # the same payment is asked for, not a second one
    expect(p.locator("#next-customer")).to_have_text("Järgmine maksja samas lauas")
    assert [s["total_cents"] for s in server.api("/api/v1/sales")] == [840]
    p.click("#next-customer")
    if p.locator("#modal").is_visible():
        p.click("#close-modal")
    expect(p.locator("#bill-chips [data-bill]")).to_have_count(0)                     # one bill is left on the table
    expect(p.locator("#subtotal")).to_have_text("7,70 €")
    p.reload()
    expect(p.locator("#subtotal")).to_have_text("7,70 €")
    p.click("#pay-button"); p.click("#confirm-payment")
    expect(p.locator("#next-customer")).to_be_visible(); p.click("#next-customer")
    expect(card(p, "Laud 01")).to_contain_text("Vaba")
    assert sorted(s["total_cents"] for s in server.api("/api/v1/sales")) == [770, 840]
    assert p.errors == []


@pytest.mark.parametrize("way", ["discount", "card", "parts", "cash_and_card"])
def test_a_window_closed_while_the_bill_is_prepared_stays_closed(browser, server, way):
    """F199: the answer came late, the window opened again by itself, and the typed cash was even taken."""
    p = till(browser, server, (1024, 768))
    open_drawer(p); add(p, "Päevasupp"); wait_quote(p)
    held = []
    p.route("**/express-order", lambda r: held.append(r))
    if way == "cash_and_card":
        p.click("#pay-button"); p.fill("#tender-input", "2,00"); p.click("#cash-then-card")
    else:
        p.click({"discount": "#bill-discount", "card": "#card-button", "parts": "#split-button"}[way])
    expect(p.locator("#modal-content")).to_contain_text("Valmistan arvet")
    p.keyboard.press("Escape")
    expect(p.locator("#modal")).to_be_hidden()
    p.wait_for_timeout(100)
    assert len(held) == 1
    with p.expect_response("**/express-order"):
        held[0].continue_()
    p.wait_for_timeout(700)
    expect(p.locator("#modal")).to_be_hidden()
    assert server.api("/api/v1/sales") == []
    p.unroute("**/express-order")
    p.click("#card-button")                                                           # and the till goes on
    expect(p.locator("#bill-remaining")).to_have_text("5,90 €")
    p.click("#bill-confirm")
    expect(p.locator("#next-customer")).to_be_visible()
    assert [s["total_cents"] for s in server.api("/api/v1/sales")] == [590]
    assert p.errors == []


def test_a_basket_changed_while_the_bill_is_prepared_is_paid_as_it_stands(browser, server):
    """F200: the till took the bill it had sent for the basket on the screen, and the card was asked for the old sum."""
    p = till(browser, server, (1024, 768))
    open_drawer(p); add(p, "Päevasupp"); wait_quote(p)
    held = []
    p.route("**/api/v1/orders/*/lines", lambda r: held.append(r))
    p.click("#card-button")
    expect(p.locator("#modal-content")).to_contain_text("Valmistan arvet")
    for _ in range(50):
        if held:
            break
        p.wait_for_timeout(100)
    assert len(held) == 1
    p.keyboard.press("Escape")
    add(p, "Kohv")
    expect(p.locator("#basket-count")).to_have_text("2")
    with p.expect_response("**/api/v1/orders/*/lines"):
        held[0].continue_()
    p.unroute("**/api/v1/orders/*/lines")
    wait_quote(p)
    expect(p.locator("#subtotal")).to_have_text("8,40 €")
    p.wait_for_timeout(300)
    p.click("#card-button")
    expect(p.locator("#bill-remaining")).to_have_text("8,40 €")
    p.click("#bill-confirm")
    expect(p.locator("#next-customer")).to_be_visible()
    assert [s["total_cents"] for s in server.api("/api/v1/sales")] == [840]


def test_the_sum_that_should_be_in_the_drawer_can_be_followed(phone, server):
    """The closing named the float, the sales and the refunds; with money put in or taken out they did not add up."""
    open_drawer(phone)
    for way, cents in (("in", 1000), ("out", 400)):
        r = httpx.post(f"{server.base}/api/v1/drawer/1/movements", headers={**HEADERS, "Idempotency-Key": str(uuid.uuid4())}, timeout=20,
                       json={"direction": way, "amount_cents": cents, "reason_code": "OTHER", "reason_text": "Proovi kanne"})
        assert r.status_code in (200, 201), r.text
    phone.reload()
    phone.click("#drawer-menu"); phone.click("#menu-close-drawer")
    expect(phone.locator("#modal-content .muted").first).to_have_text(
        "Kassas peaks olema 56,00 € (vahetusraha 50,00 € + müük 0,00 € − tagastused 0,00 € + sissemaksed 10,00 € − väljamaksed 4,00 €).")
