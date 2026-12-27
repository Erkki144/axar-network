"""#81 O2b: the till's own node and the centre as two real servers. The PIN is
typed in the browser, the centre is then really stopped, and work goes on."""

from __future__ import annotations

import base64
import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from playwright.sync_api import expect
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from axar_pos import auth, authority
from axar_pos.db import init_db, make_engine, seed_demo
from axar_pos.models import Device, DeviceInbox, DeviceJournalEntry, DrawerSession, Register, Sale, SyncOutbox
from conftest import Server
from test_cashier_ui import add, open_drawer, pay
from test_server_auth import KEY, auth_server, login  # noqa: F401 - fixture

TILL_KEY = base64.urlsafe_b64encode(b"t" * 32).decode()      # test-only key of the till's node


@pytest.fixture
def edge_till(browser, auth_server, tmp_path):
    enrolled = httpx.post(f"{auth_server.base}/api/v1/auth/devices/enroll",
                          json={"code": auth_server.enroll_code()}).json()
    device, token = enrolled["device"]["id"], enrolled["device_token"]

    def set_up(env):                      # what installing a till's node will do (#72)
        f = init_db(make_engine(env["AXAR_POS_DATABASE_URL"]))
        seed_demo(f)
        with f.begin() as s:
            reg = s.scalar(select(Register).where(Register.tenant_id == "demo", Register.code == "KASSA1"))
            s.add(Device(id=device, tenant_id="demo", location_id=reg.location_id, register_id=reg.id, name="Kassa 1",
                         token_hash=auth.token_hash(token), enrolled_by="setup",
                         created_at=datetime.now(timezone.utc)))
    (tmp_path / "till").mkdir()
    srv = Server(tmp_path / "till", {
        "AXAR_POS_DEMO_IDENTITY": None, "AXAR_POS_SEED_DEMO": None, "AXAR_POS_SECRET_KEY": TILL_KEY,
        "AXAR_POS_EDGE_DEVICE_ID": device, "AXAR_POS_CENTRAL_URL": auth_server.base,
        "AXAR_POS_EDGE_DEVICE_TOKEN": token,
        "AXAR_POS_CENTRAL_PUBLIC_KEY": authority.public_key(KEY)}, before_start=set_up)
    ctx = browser.new_context(viewport={"width": 1024, "height": 768})
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{srv.base}/one/")
    page.evaluate("t => localStorage.setItem('axar.one.device.v1', t)", token)
    page.reload()
    page.srv = srv
    expect(page.locator("#auth-title")).to_have_text("Sisselogimine")
    yield page
    assert errors == [], errors
    ctx.close()
    srv.stop()


def lock(page):
    page.click("#lock-button")
    expect(page.locator("#auth-title")).to_have_text("Sisselogimine")


def test_a_till_revoked_in_office_says_so_instead_of_wrong_pin(edge_till, auth_server):
    eng = create_engine(auth_server.env["AXAR_POS_DATABASE_URL"])
    with Session(eng) as s:
        for d in s.scalars(select(Device)):
            d.revoked_at = datetime.now(timezone.utc)
        s.commit()
    eng.dispose()
    login(edge_till, "Kati", "4829")
    expect(edge_till.locator("#auth-content .dialog-error")).to_contain_text("Keskserver ei luba seda kassat")


def test_pin_opens_the_till_and_sells_after_the_centre_has_gone(edge_till, auth_server):
    p = edge_till
    login(p, "Kati", "0000")
    expect(p.locator("#auth-content .dialog-error")).to_have_text("Vale PIN.")            # the centre said so
    login(p, "Kati", "4829")
    expect(p.locator("#cashier-name")).to_have_text("Kati")
    open_drawer(p)
    lock(p)
    auth_server.stop()
    login(p, "Mart", "7351")                                   # real PIN, but never used on this till
    expect(p.locator("#auth-content .dialog-error")).to_contain_text("See kassa seda PIN-i ei tunne")
    start = time.monotonic()
    login(p, "Kati", "4829")
    expect(p.locator("#cashier-name")).to_have_text("Kati")
    assert time.monotonic() - start < 5
    add(p, "Kohv")
    pay(p, "5,00")
    expect(p.locator("#change-due")).to_have_text("Tagasi 2,50 €")
    eng = create_engine(p.srv.env["AXAR_POS_DATABASE_URL"])
    with Session(eng) as s:
        [sale] = s.scalars(select(Sale)).all()
        assert (sale.cashier_id, sale.total_cents) == (auth_server.staff["Kati"], 250)
        assert [e.entry_type for e in s.scalars(select(DeviceJournalEntry).order_by(DeviceJournalEntry.seq))] == \
            ["drawer_open", "sale"]
    eng.dispose()


def test_centre_lock_stays_locked_after_real_disconnect(edge_till, auth_server):
    p = edge_till
    login(p, "Kati", "4829")
    expect(p.locator("#cashier-name")).to_have_text("Kati")
    lock(p)
    for pin in ("0000", "1111", "2222", "3333", "4444"):
        login(p, "Kati", pin)
        expect(p.locator("#pin-submit")).to_be_enabled()
        expect(p.locator("#pin-input")).to_have_value("")
        expect(p.locator("#auth-content .dialog-error")).to_have_text("Vale PIN.")
    login(p, "Kati", "4829")
    expect(p.locator("#auth-content .dialog-error")).to_contain_text("Liiga palju valesid PIN-e")
    auth_server.stop()
    login(p, "Kati", "4829")
    expect(p.locator("#auth-content .dialog-error")).to_contain_text("Liiga palju valesid PIN-e")
    expect(p.locator("#auth-title")).to_have_text("Sisselogimine")
    eng = create_engine(p.srv.env["AXAR_POS_DATABASE_URL"])
    with Session(eng) as s:
        assert not s.scalars(select(Sale)).all()
    eng.dispose()


def rows(srv, model):
    eng = create_engine(srv.env["AXAR_POS_DATABASE_URL"])
    with Session(eng) as s:
        out = list(s.scalars(select(model)))
    eng.dispose()
    return out


def until(check, seconds=30):
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, "did not happen in time"
        time.sleep(0.2)


def test_sales_made_while_the_centre_was_down_arrive_by_themselves_after_sign_out(edge_till, auth_server):
    """Nobody is signed in and nobody presses anything when the centre comes back."""
    p = edge_till
    login(p, "Kati", "4829")
    expect(p.locator("#cashier-name")).to_have_text("Kati")
    auth_server.stop()
    open_drawer(p)
    for _ in range(2):
        add(p, "Kohv")
        pay(p, "5,00")
        expect(p.locator("#change-due")).to_have_text("Tagasi 2,50 €")
        p.keyboard.press("Escape")
    lock(p)
    until(lambda: any(r.attempts for r in rows(p.srv, SyncOutbox)))          # really tried and failed
    assert [r.status for r in rows(p.srv, SyncOutbox)] == ["pending"] * 3
    auth_server.start()
    until(lambda: all(r.status != "pending" for r in rows(p.srv, SyncOutbox)), 60)
    # The till's shift arrives before its sales, so nobody has to open a drawer at the centre (#252).
    got = rows(auth_server, DeviceInbox)
    assert [(r.seq, r.entry_type, r.status, r.reason) for r in got] == \
        [(1, "drawer_open", "accepted", None), (2, "sale", "accepted", None), (3, "sale", "accepted", None)]
    [shift] = rows(auth_server, DrawerSession)
    assert (shift.status, shift.opened_by, shift.opening_float_cents, shift.cash_sales_cents, shift.sale_count) == \
        ("open", auth_server.staff["Kati"], 5000, 500, 2)
    time.sleep(3)                                                            # further rounds send nothing twice
    assert len(rows(auth_server, DeviceInbox)) == 3 and len(rows(auth_server, Sale)) == 2


def test_a_till_whose_sync_was_stopped_says_so_and_still_sells(edge_till):
    p = edge_till
    login(p, "Kati", "4829")
    expect(p.locator("#cashier-name")).to_have_text("Kati")
    open_drawer(p)
    expect(p.locator("#offline-banner")).to_be_hidden()
    add(p, "Kohv")
    pay(p, "5,00")
    until(lambda: [r.status != "pending" for r in rows(p.srv, SyncOutbox)] == [True, True])
    eng = create_engine(p.srv.env["AXAR_POS_DATABASE_URL"])
    with Session(eng) as s:
        s.scalars(select(SyncOutbox).where(SyncOutbox.entry_type == "sale")).one().status = "rejected"
        s.commit()
    eng.dispose()
    p.reload()
    expect(p.locator("#offline-banner")).to_contain_text("ei jõua enam keskserverisse")
    add(p, "Kohv")
    pay(p, "5,00")
    until(lambda: len(rows(p.srv, Sale)) == 2)


def test_sales_waiting_for_over_an_hour_are_reported_and_the_till_still_sells(edge_till, auth_server):
    p = edge_till
    login(p, "Kati", "4829")
    expect(p.locator("#cashier-name")).to_have_text("Kati")
    open_drawer(p)
    auth_server.stop()
    add(p, "Kohv")
    pay(p, "5,00")
    until(lambda: any(r.entry_type == "sale" for r in rows(p.srv, SyncOutbox)))
    p.reload()
    p.wait_for_selector("#product-grid .product")
    expect(p.locator("#offline-banner")).to_be_hidden()                      # a short break is nobody's worry
    eng = create_engine(p.srv.env["AXAR_POS_DATABASE_URL"])
    with Session(eng) as s:
        s.scalars(select(SyncOutbox).where(SyncOutbox.entry_type == "sale")).one().created_at = datetime.now(timezone.utc) - timedelta(minutes=61)
        s.commit()
    eng.dispose()
    p.reload()
    banner = p.locator("#offline-banner")
    expect(banner).to_have_class("offline-banner warn")
    expect(banner).to_contain_text("pole üle tunni aja keskserverisse jõudnud")
    add(p, "Kohv")
    pay(p, "5,00")
    until(lambda: len(rows(p.srv, Sale)) == 2)
    auth_server.start()
    until(lambda: all(r.status != "pending" for r in rows(p.srv, SyncOutbox)), 90)
    p.reload()
    p.wait_for_selector("#product-grid .product")
    expect(banner).to_be_hidden()
