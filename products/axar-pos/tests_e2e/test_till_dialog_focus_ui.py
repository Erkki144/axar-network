"""UX gate step 4a (#60, owner 15.12): dialogs and the PIN screen own the keyboard on the till.

Found on main 788a2ce at 1024x768: with the cash payment dialog open, Tab left the dialog after the last
button and walked the menu, the drawer menu, the search field and every product behind the overlay.
Enter on a product (or a keyboard-wedge barcode scanner) added it to the basket behind the dialog: the
dialog still asked 2,50 EUR, the basket said 5,80 EUR, the sale was 2,50 EUR and the second product then
vanished from the basket - the cashier believed it was sold. The PIN screen had the same leak. After a
dialog closed, focus was lost on <body>.

Now everything behind an open dialog or the PIN screen is inert, Tab cycles inside it, Escape and the
close button return focus to the button that opened the dialog (or the payment button, or the first
product), and the money stays what the server quoted."""

from __future__ import annotations

import uuid

import httpx
import pytest
from playwright.sync_api import expect

from conftest import HEADERS, Server
from test_cashier_ui import add, open_drawer, wait_quote
from test_server_auth import auth_server, login, till  # noqa: F401  (fixtures)

WHERE = """(() => { const a = document.activeElement;
  return { id: a.id, inModal: !!a.closest('#modal'), inAuth: !!a.closest('#auth-screen'), body: a === document.body }; })()"""


@pytest.fixture(scope="module")
def srv(tmp_path_factory):
    s = Server(tmp_path_factory.mktemp("dialog-focus"))
    yield s
    s.stop()


def tab_walk(page, n):
    seen = []
    for _ in range(n):
        page.keyboard.press("Tab")
        seen.append(page.evaluate(WHERE))
    return seen


def test_payment_dialog_keeps_keyboard_and_basket_cannot_change_behind_it(browser, srv):
    ctx = browser.new_context(viewport={"width": 1024, "height": 768})
    p = ctx.new_page()
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.goto(f"{srv.base}/one/")
    p.wait_for_selector("#product-grid .product")

    # Opening the drawer: Tab never leaves the dialog; Escape does not drop focus on <body>.
    p.locator("#open-drawer").click()
    expect(p.locator("#modal")).to_be_visible()
    walk = tab_walk(p, 12)
    assert all(w["inModal"] or w["body"] for w in walk), walk          # <body> = the wrap-around stop
    assert {w["id"] for w in walk} >= {"float-input", "confirm-open-drawer", "close-modal"}
    p.keyboard.press("Escape")
    expect(p.locator("#modal")).to_be_hidden()
    assert not p.evaluate(WHERE)["body"]
    open_drawer(p)
    assert not p.evaluate(WHERE)["body"]                                # after success too

    add(p, "Kohv")
    wait_quote(p)
    expect(p.locator("#total")).to_have_text("2,50 €")
    p.locator("#pay-button").click()
    expect(p.locator("#tender-input")).to_be_focused()
    walk = tab_walk(p, 40)
    assert all(w["inModal"] or w["body"] for w in walk), walk
    # Nothing behind the dialog can take focus (so no Enter or scanner reaches a product), and the
    # "/" search shortcut stays off.
    assert p.evaluate("document.querySelector('.app-shell').inert") is True
    p.locator("#tender-input").focus()
    p.evaluate("document.querySelector('#product-grid .product').focus()")
    assert p.evaluate(WHERE)["id"] == "tender-input"
    p.keyboard.press("/")
    assert p.evaluate(WHERE)["id"] == "tender-input"
    p.locator("#tender-input").fill("")
    expect(p.locator("#basket-count")).to_have_text("1")
    expect(p.locator("#total")).to_have_text("2,50 €")
    expect(p.locator("#modal .amount").first).to_have_text("2,50 €")

    # Escape cancels the payment and gives focus back to the button that opened it.
    p.keyboard.press("Escape")
    expect(p.locator("#modal")).to_be_hidden()
    expect(p.locator("#pay-button")).to_be_focused()
    assert p.evaluate("document.querySelector('.app-shell').inert") is False
    expect(p.locator("#basket-count")).to_have_text("1")

    # The sale is exactly what was on screen: one Kohv, 2,50; the basket is empty afterwards.
    p.locator("#pay-button").click()
    p.locator("#tender-input").fill("20")
    p.locator("#confirm-payment").click()
    expect(p.locator("#modal-content")).to_contain_text("Makse kinnitatud")
    expect(p.locator("#modal-content .receipt").first).to_contain_text("KOKKU")      # read from the server
    receipt = p.locator("#modal-content .receipt").first.inner_text()
    assert "KOKKU                             2,50 €" in receipt, receipt
    assert "Cappuccino" not in receipt
    assert errors == []
    ctx.close()


def test_pin_screen_keeps_keyboard_after_lock(till, auth_server):  # noqa: F811
    login(till, "Kati", "4829")
    expect(till.locator("#auth-screen")).to_be_hidden()
    open_drawer(till)
    add(till, "Kohv")
    expect(till.locator("#basket-count")).to_have_text("1")
    till.click("#lock-button")
    expect(till.locator("#auth-screen")).to_be_visible()
    expect(till.locator("#auth-title")).to_have_text("Sisselogimine")
    walk = tab_walk(till, 30)
    assert all(w["inAuth"] or w["body"] for w in walk), walk
    assert till.evaluate("document.querySelector('.app-shell').inert") is True
    login(till, "Kati", "4829")
    expect(till.locator("#auth-screen")).to_be_hidden()
    assert till.evaluate("document.querySelector('.app-shell').inert") is False
    expect(till.locator("#basket-count")).to_have_text("1")             # nothing was added while locked


def test_enter_in_a_dialog_is_not_pressed_again_on_the_button_that_opened_it(browser, srv):
    """F131: the focus goes back to that button while the key is still being handled; the dialog opened again."""
    ctx = browser.new_context(viewport={"width": 1024, "height": 768})
    p = ctx.new_page()
    p.goto(f"{srv.base}/one/")
    p.locator("#product-grid .product", has_text="Vaba summa").first.click()
    p.fill("#free-amount", "3,00")
    p.press("#free-amount", "Enter")
    expect(p.locator("#basket-count")).to_have_text("1")
    p.wait_for_timeout(300)
    expect(p.locator("#modal")).to_be_hidden()
    p.locator("#product-grid .product", has_text="Kohv").first.click()
    p.get_by_role("button", name="Märkus köögile: Kohv").click()
    p.locator("#modal input").first.fill("kiire")
    p.locator("#modal input").first.press("Enter")
    p.wait_for_timeout(300)
    expect(p.locator("#modal")).to_be_hidden()
    expect(p.locator("#checkout-panel")).to_contain_text("kiire")
    ctx.close()


def shift(srv):
    """An open drawer, whoever opened it."""
    rid = srv.api("/api/v1/registers")[0]["id"]
    d = srv.api(f"/api/v1/registers/{rid}/drawer")["drawer"]
    if not d:
        r = httpx.post(f"{srv.base}/api/v1/drawer/open", json={"register_id": rid, "opening_float_cents": 5000},
                       headers=HEADERS, timeout=5)
        assert r.status_code == 201, r.text
        d = srv.api(f"/api/v1/registers/{rid}/drawer")["drawer"]
    return d


def money_comes_in(srv, drawer):
    """Another screen puts 10 euros in: the sum on the button is a new one, so the button is drawn anew. (The same
    state read again leaves it standing: test_till_press_ui.)"""
    r = httpx.post(f"{srv.base}/api/v1/drawer/{drawer['id']}/movements", timeout=5,
                   json={"direction": "in", "amount_cents": 1000, "reason_code": "OTHER", "reason_text": "vahetusraha"},
                   headers={**HEADERS, "Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text


def test_the_drawer_button_keeps_the_focus_when_its_state_is_read_again(browser, srv):
    """F131: the state of the drawer comes back at any moment and draws its button anew (#330 CI 27.12)."""
    drawer = shift(srv)
    ctx = browser.new_context(viewport={"width": 1024, "height": 768})
    p = ctx.new_page()
    p.goto(f"{srv.base}/one/")
    p.wait_for_selector("#product-grid .product")
    button = p.locator("#open-drawer, #drawer-menu")
    button.click()
    p.keyboard.press("Escape")
    expect(button).to_be_focused()
    button.evaluate("b => { b.dataset.old = '1'; }")
    money_comes_in(srv, drawer)
    with p.expect_response("**/drawer"):
        p.evaluate("window.dispatchEvent(new Event('online'))")
    expect(p.locator("[data-old]")).to_have_count(0)          # it really was drawn anew
    p.wait_for_timeout(300)
    expect(button).to_be_focused()
    ctx.close()


def test_the_focus_returns_to_a_button_that_was_drawn_anew_behind_the_dialog(browser, srv):
    """The state of the drawer came back while the dialog was open: its button is a new one, the place is the same."""
    drawer = shift(srv)
    ctx = browser.new_context(viewport={"width": 1024, "height": 768})
    p = ctx.new_page()
    with p.expect_response("**/drawer"):
        p.goto(f"{srv.base}/one/")
    p.wait_for_selector("#product-grid .product")
    p.wait_for_timeout(300)
    button = p.locator("#open-drawer, #drawer-menu")
    button.evaluate("b => { b.dataset.old = '1'; }")
    button.click()
    expect(p.locator("#modal")).to_be_visible()
    money_comes_in(srv, drawer)
    with p.expect_response("**/drawer"):
        p.evaluate("window.dispatchEvent(new Event('online'))")
    expect(p.locator("[data-old]")).to_have_count(0)          # it really was drawn anew
    p.keyboard.press("Escape")
    expect(button).to_be_focused()
    ctx.close()
