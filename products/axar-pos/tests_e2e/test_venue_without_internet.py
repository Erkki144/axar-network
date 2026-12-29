"""Owner 28.12: two tills and the kitchen of one place go on without the internet.

The place has its own small computer (deploy/selfhost); the tills and the kitchen screen reach it over the local
network. Here every way out is cut: a page may ask only its own server, and the server may connect only to itself.
Every attempt to go further is written down and fails the test, also when nobody would have noticed it.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from conftest import Server
from test_cashier_ui import add, open_drawer, pay, sales
from test_cross_device_orders import open_table

CUT = '''
import os, socket
_connect, _find = socket.socket.connect, socket.getaddrinfo
def _refuse(what):
    with open(os.environ["AXAR_TEST_WAY_OUT"], "a") as f:
        f.write(f"{what}\\n")
    raise OSError(101, "Network is unreachable")
def connect(self, to):
    if isinstance(to, tuple) and to[0] not in ("127.0.0.1", "::1", "localhost"):
        _refuse(to)
    return _connect(self, to)
def getaddrinfo(host, *a, **kw):
    if host not in (None, "", "127.0.0.1", "::1", "localhost", b"127.0.0.1", b"localhost"):
        _refuse(host)
    return _find(host, *a, **kw)
socket.socket.connect, socket.getaddrinfo = connect, getaddrinfo
'''


@pytest.fixture
def venue(browser, tmp_path):
    site, tried = tmp_path / "cut", tmp_path / "way_out.txt"
    site.mkdir()
    (site / "sitecustomize.py").write_text(CUT)
    tried.write_text("")
    srv = Server(tmp_path, {"PYTHONPATH": str(site), "AXAR_TEST_WAY_OUT": str(tried), "AXAR_POS_INPROCESS_WORKER": "1"})
    outside, pages = [], []

    def gate(route):
        if route.request.url.startswith(srv.base):
            route.continue_()
        else:
            outside.append(route.request.url)
            route.abort("internetdisconnected")

    def device(width=1024, height=768):
        ctx = browser.new_context(viewport={"width": width, "height": height})
        ctx.route("**/*", gate)
        page = ctx.new_page()
        page.errors = []
        page.on("pageerror", lambda e: page.errors.append(str(e)))
        page.goto(f"{srv.base}/one/")
        page.wait_for_selector("#product-grid .product")
        pages.append(page)
        return page
    srv.device, srv.tried = device, tried
    yield srv
    for p in pages:
        assert p.errors == [], p.errors
        p.context.close()
    srv.stop()
    assert outside == [], f"a page asked the internet: {outside}"
    assert tried.read_text() == "", f"the server went for the internet: {tried.read_text()}"


def bill(srv, table):
    return next(t for t in srv.api("/api/v1/tables") if t["name"] == table)["open_order"]


def test_two_tills_and_the_kitchen_work_from_the_place_itself(venue):
    a, b, kitchen = venue.device(), venue.device(390, 844), venue.device()
    open_drawer(a)
    kitchen.click('[data-mode="kitchen"]')
    open_table(a, "Laud 01")
    add(a, "Päevasupp", 2)
    expect(a.locator("#basket-count")).to_have_text("2")
    a.click("#send-button")
    expect(kitchen.locator(".ticket", has_text="Laud 01")).to_contain_text("2 × Päevasupp", timeout=10_000)
    open_table(b, "Laud 01")                                              # the waiter's phone: the same bill
    add(b, "Kohv")
    expect(a.locator("#basket-count")).to_have_text("3", timeout=10_000)
    kitchen.locator(".ticket", has_text="Laud 01").locator(".ticket-ready").click()
    expect(kitchen.locator(".ticket", has_text="Laud 01")).to_contain_text("VALMIS")

    pay(a, "20,00")
    expect(a.locator("#change-due")).to_be_visible(timeout=10_000)
    assert len(sales(venue)) == 1 and bill(venue, "Laud 01") is None


def test_a_power_cut_of_the_small_computer_loses_nothing(venue):
    a, b = venue.device(), venue.device()
    open_drawer(a)
    open_table(a, "Laud 02")
    add(a, "Kohv", 2)
    a.click("#send-button")
    expect(a.locator("#send-button")).to_contain_text("kööki saadetud")
    before = bill(venue, "Laud 02")
    venue.proc.kill()                                                     # no goodbye, as when the plug is pulled
    venue.proc.wait(5)
    venue.start()
    after = bill(venue, "Laud 02")
    assert after == before and after["item_count"] == 2
    assert len(venue.api("/api/v1/kitchen/tickets")) == 1
    open_table(b, "Laud 02")                                              # nobody loaded a page again
    expect(b.locator("#basket-count")).to_have_text("2", timeout=10_000)
    add(b, "Tee")
    expect(a.locator("#basket-count")).to_have_text("3", timeout=15_000)
    pay(a, "20,00")
    expect(a.locator("#change-due")).to_be_visible(timeout=10_000)
    assert len(sales(venue)) == 1


def test_the_gate_itself_works(venue):
    """Otherwise a silent gate would prove nothing."""
    import subprocess
    import sys
    r = subprocess.run([sys.executable, "-c", "import socket; socket.create_connection(('example.com', 443), 2)"],
                       env=venue.env, capture_output=True, text=True)
    assert r.returncode != 0 and "example.com" in venue.tried.read_text()
    venue.tried.write_text("")
