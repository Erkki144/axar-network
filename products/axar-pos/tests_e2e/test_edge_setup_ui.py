"""#72 / #81: a new till, from an empty folder to a sale the centre has: the person types the
OFFICE code and a PIN. Two real servers; nothing is put into the till's database by the test."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from axar_pos.models import DeviceInbox, Sale
from conftest import Server
from test_cashier_ui import add, open_drawer, pay
from test_edge_login_ui import rows, until
from test_server_auth import auth_server, login  # noqa: F401 - fixture


@pytest.fixture
def new_till(browser, auth_server, tmp_path):
    folder = tmp_path / "till"
    folder.mkdir()
    srv = Server(folder, {"AXAR_POS_DEMO_IDENTITY": None, "AXAR_POS_SEED_DEMO": None, "AXAR_POS_SECRET_KEY": None,
                          "AXAR_POS_CENTRAL_URL": auth_server.base, "AXAR_POS_EDGE_STATE": str(folder / "till.json")})
    ctx = browser.new_context(viewport={"width": 1024, "height": 768})
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{srv.base}/one/")
    page.srv = srv
    yield page
    assert errors == [], errors
    ctx.close()
    srv.stop()


def enter(page, code):
    expect(page.locator("#auth-title")).to_have_text("Seadme registreerimine")
    expect(page.locator("#enroll-code")).to_be_focused()
    page.keyboard.type(code)
    page.keyboard.press("Enter")


def test_code_pin_sale_and_the_centre_has_it(new_till, auth_server):
    p = new_till
    enter(p, "AAAA-BBBB-CCCC-DDDD")
    expect(p.locator("#auth-content .dialog-error")).to_contain_text("Küsi juhilt uus kood")
    code = auth_server.enroll_code()
    auth_server.stop()
    p.fill("#enroll-code", code)
    p.click("#enroll-submit")
    expect(p.locator("#auth-content .dialog-error")).to_contain_text("Keskserver ei vasta")
    auth_server.start()
    p.click("#enroll-submit")                                  # the same code, still in the field
    expect(p.locator("#auth-title")).to_have_text("Sisselogimine")
    expect(p.locator("#device-where")).to_contain_text("Demo kohvik")
    expect(p.locator("#device-where")).to_contain_text("Kassa 1")
    login(p, "Kati", "4829")
    expect(p.locator("#cashier-name")).to_have_text("Kati")
    open_drawer(p)
    add(p, "Kohv")
    pay(p, "5,00")
    expect(p.locator("#change-due")).to_have_text("Tagasi 2,50 €")
    until(lambda: rows(auth_server, DeviceInbox))
    [got], [sale] = rows(auth_server, DeviceInbox), rows(p.srv, Sale)
    assert (got.seq, got.entry_type, sale.total_cents, sale.cashier_id) == (1, "sale", 250, auth_server.staff["Kati"])


def test_after_a_restart_only_the_pin_is_asked_also_without_the_centre(new_till, auth_server):
    p = new_till
    enter(p, auth_server.enroll_code())
    login(p, "Kati", "4829")
    expect(p.locator("#cashier-name")).to_have_text("Kati")
    open_drawer(p)
    auth_server.stop()
    p.srv.stop()
    p.srv.start()
    p.click("#lock-button")
    p.reload()
    login(p, "Kati", "4829")
    expect(p.locator("#cashier-name")).to_have_text("Kati")
    add(p, "Kohv")
    pay(p, "5,00")
    expect(p.locator("#change-due")).to_have_text("Tagasi 2,50 €")
