"""#72 / #81: a new till, from an empty folder to a sale the centre has: the person types the
OFFICE code and a PIN. Two real servers; nothing is put into the till's database by the test."""

from __future__ import annotations

import subprocess
import sys

import httpx
import pytest
from playwright.sync_api import expect

from axar_pos.models import DeviceInbox, Sale
from conftest import ROOT, Server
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


def open_central_drawer(srv):
    """The same register's drawer at the centre; without it a sale is received but waits for a manager."""
    api = f"{srv.base}/api/v1"
    got = httpx.post(f"{api}/auth/devices/enroll", json={"code": srv.enroll_code()}).json()
    h = {"X-Device-Token": got["device_token"]}
    session = httpx.post(f"{api}/auth/pin-login", headers=h, json={"pin": "4829"}).json()
    r = httpx.post(f"{api}/drawer/open", headers={**h, "Authorization": f"Bearer {session['token']}"},
                   json={"register_id": got["device"]["register_id"], "opening_float_cents": 0})
    assert r.status_code == 201, r.text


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
    open_central_drawer(auth_server)
    login(p, "Kati", "4829")
    expect(p.locator("#cashier-name")).to_have_text("Kati")
    open_drawer(p)
    add(p, "Kohv")
    pay(p, "5,00")
    expect(p.locator("#change-due")).to_have_text("Tagasi 2,50 €")
    until(lambda: rows(auth_server, DeviceInbox))
    [got], [sale] = rows(auth_server, DeviceInbox), rows(p.srv, Sale)
    assert (got.seq, got.entry_type, sale.total_cents, sale.cashier_id) == (1, "sale", 250, auth_server.staff["Kati"])
    assert (got.status, got.reason) == ("accepted", None)                    # recorded, not only received
    [recorded] = rows(auth_server, Sale)
    assert (recorded.id, recorded.total_cents, recorded.vat_cents, recorded.cashier_id) == \
        (got.sale_id, 250, sale.vat_cents, auth_server.staff["Kati"])


def test_a_code_of_another_register_is_explained(new_till, auth_server):
    """This machine is already the till of KASSA1 at the centre; its browser forgot that."""
    p = new_till
    enter(p, auth_server.enroll_code())
    expect(p.locator("#auth-title")).to_have_text("Sisselogimine")
    p.evaluate("localStorage.clear()")
    p.reload()
    out = subprocess.run([sys.executable, "-m", "axar_pos.cli", "enroll-code", "--tenant", "demo", "--location", "POOD1",
                          "--register", "KASSA2", "--name", "Kassa 2"], cwd=ROOT, env=auth_server.env, check=True,
                         capture_output=True, text=True)
    enter(p, out.stdout.strip().rsplit(" ", 1)[1])
    expect(p.locator("#auth-content .dialog-error")).to_contain_text("See kood on teise kassa jaoks")
    p.fill("#enroll-code", auth_server.enroll_code())
    p.click("#enroll-submit")
    expect(p.locator("#auth-title")).to_have_text("Sisselogimine")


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
