"""#72 / #81: a new till, from an empty folder to a sale the centre has: the person types the
OFFICE code and a PIN. Two real servers; nothing is put into the till's database by the test."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from datetime import date, datetime, timezone

import httpx
import pytest
from playwright.sync_api import expect
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from axar_pos import auth, catalog, inventory, offline, services
from axar_pos.models import (Device, DeviceInbox, DiningTable, DrawerSession, EdgeSyncState, OrderLine, Payment, Product, Refund,
                             RefundLine, Register, Sale, Staff, StockMovement, Warehouse)
from conftest import ROOT, Server
from test_bill_payments_ui import tender
from test_cashier_ui import add, drawer_action, open_drawer, pay, wait_quote
from test_edge_login_ui import lock, rows, until
from test_refund_limit_ui import owner_token
from test_server_auth import OWNER_PW, auth_server, login  # noqa: F401 - fixture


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
    until(lambda: len(rows(auth_server, DeviceInbox)) == 2)                  # the shift, then the sale
    [shift, got], [sale] = rows(auth_server, DeviceInbox), rows(p.srv, Sale)
    assert (shift.seq, shift.entry_type, shift.status) == (1, "drawer_open", "accepted")
    assert (got.seq, got.entry_type, sale.total_cents, sale.cashier_id) == (2, "sale", 250, auth_server.staff["Kati"])
    assert (got.status, got.reason) == ("accepted", None)                    # recorded, not only received
    [recorded] = rows(auth_server, Sale)
    assert (recorded.id, recorded.total_cents, recorded.vat_cents, recorded.cashier_id) == \
        (got.sale_id, 250, sale.vat_cents, auth_server.staff["Kati"])
    p.keyboard.press("Escape")
    drawer_action(p, "menu-close-drawer")                                   # counted and closed on the till only
    p.fill("#counted-input", "52,50")
    p.click("#close-next")
    p.click("#confirm-close")
    until(lambda: [d.status for d in rows(auth_server, DrawerSession)] == ["closed"])
    [d] = rows(auth_server, DrawerSession)
    assert (d.opening_float_cents, d.expected_cents, d.counted_cents, d.variance_cents, d.closed_by) == \
        (5000, 5250, 5250, 0, auth_server.staff["Kati"])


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


def test_a_lost_tills_shift_is_closed_in_office(new_till, auth_server):
    """The till's database is gone with its shift open. The manager revokes the device and closes the shift in OFFICE."""
    p = new_till
    enter(p, auth_server.enroll_code())
    login(p, "Kati", "4829")
    open_drawer(p)
    add(p, "Kohv")
    pay(p, "5,00")
    expect(p.locator("#change-due")).to_have_text("Tagasi 2,50 €")
    until(lambda: [x.status for x in rows(auth_server, DeviceInbox)] == ["accepted"] * 2)
    p.srv.stop()                                                            # the machine is gone for good
    o = p.context.new_page()
    errors = []
    o.on("pageerror", lambda e: errors.append(str(e)))
    o.goto(f"{auth_server.base}/office/")
    o.fill("#login-tenant", "demo")
    o.fill("#login-user", "owner")
    o.fill("#login-password", OWNER_PW)
    o.fill("#login-totp", auth.totp_at(auth_server.env["_TOTP"], int(time.time()) // 30 + 1))
    o.click("#login-submit")
    o.click("#office-tab-shifts")
    expect(o.locator("#shift-list .recon-row")).to_have_count(1)
    expect(o.locator(".shift-stranded")).to_have_count(0)                   # the device is still valid: nothing to press
    o.click("#office-tab-devices")
    o.click(".device-revoke")
    expect(o.locator(".device-revoke-note")).to_contain_text("lase tal enne saata kõik müügid ja tagastused")
    o.click(".device-revoke-confirm")
    expect(o.locator(".recon-row.warning[data-device]")).to_have_count(1)
    o.click("#office-tab-shifts")
    expect(o.locator(".shift-stranded")).to_contain_text("ei saa seda enam ise sulgeda")
    o.click(".shift-stranded button")
    o.click("#shift-close-confirm")
    expect(o.locator(".shift-stranded .dialog-error")).to_contain_text("Sisesta loetud sularaha")
    o.fill("#shift-close-counted", "52,00")
    o.click("#shift-close-confirm")
    expect(o.locator(".shift-stranded .dialog-error")).to_contain_text("Kirjuta põhjus")
    assert [d.status for d in rows(auth_server, DrawerSession)] == ["open"]
    o.fill("#shift-close-note", "kassa läks katki")
    o.click("#shift-close-confirm")
    expect(o.locator('#shift-list [data-fig="variance"]')).to_contain_text("0,50")
    expect(o.locator(".shift-stranded")).to_have_count(0)
    o.click("#office-tab-recon")
    o.click("#office-tab-shifts")                                           # read again from the server
    expect(o.locator('#shift-list [data-fig="counted"]')).to_contain_text("52,00")
    [d] = rows(auth_server, DrawerSession)
    assert (d.status, d.expected_cents, d.counted_cents, d.variance_cents, d.note) == \
        ("closed", 5250, 5200, -50, "kassa läks katki")
    o.set_viewport_size({"width": 360, "height": 740})
    assert o.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert errors == [], errors


def test_a_new_price_from_office_reaches_the_open_till(new_till, auth_server):
    """P1-1d: nobody reloads or signs in again; the sale at the new price is accepted at the centre."""
    p = new_till
    enter(p, auth_server.enroll_code())
    login(p, "Kati", "4829")
    open_drawer(p)
    add(p, "Kohv")
    expect(p.locator("#total")).to_have_text("2,50 €")
    eng = create_engine(auth_server.env["AXAR_POS_DATABASE_URL"])
    now = datetime.now(timezone.utc)
    with Session(eng) as s, s.begin():
        coffee = s.scalar(select(Product).where(Product.name == "Kohv"))
        v = catalog.propose_price(s, coffee.tenant_id, actor="a", now=now, product_id=coffee.id, price_list_id=None,
                                  price_cents=300)
        s.flush()
        catalog.approve_price(s, coffee.tenant_id, v.id, approver="b", now=now)
    eng.dispose()
    expect(p.locator("#total")).to_have_text("3,00 €", timeout=60_000)
    pay(p, "5,00")
    expect(p.locator("#change-due")).to_have_text("Tagasi 2,00 €")
    until(lambda: len(rows(auth_server, DeviceInbox)) == 2)
    assert [(x.status, x.reason) for x in rows(auth_server, DeviceInbox)] == [("accepted", None)] * 2
    assert [x.total_cents for x in rows(auth_server, Sale)] == [300]


def return_a_sealed_pack(p, auth_server):
    """The centre is down: two packs sold, one put back to stock at the till. Returns the stock item."""
    [coffee] = [x for x in rows(auth_server, Product) if x.name == "Kohv"]

    def office(path, body):
        r = httpx.post(f"{auth_server.base}/api/v1/inventory/{path}", json=body,
                       headers={"Authorization": f"Bearer {owner_token(auth_server)}"})
        assert r.status_code in (200, 201), r.text
        return r.json()

    location = rows(auth_server, Register)[0].location_id
    if not [w for w in rows(auth_server, Warehouse) if w.location_id == location and w.is_default]:
        office("warehouses", {"location_id": location, "code": "W1", "name": "Ladu", "is_default": True})
    item = office("items", {"sku": "PAKK", "name": "Kohvipakk", "kind": "resale", "uom": "pcs"})["id"]
    office("sell-item", {"product_id": coffee.id, "item_id": item})
    enter(p, auth_server.enroll_code())
    login(p, "Mart", "7351")                                                # known on this till from now on
    expect(p.locator("#cashier-name")).to_have_text("Mart")
    lock(p)
    login(p, "Kati", "4829")
    expect(p.locator("#cashier-name")).to_have_text("Kati")
    open_drawer(p)
    auth_server.stop()
    add(p, "Kohv", 2)
    pay(p, "10,00")
    expect(p.locator("#change-due")).to_have_text("Tagasi 5,00 €")
    p.click("#next-customer")
    p.click('[data-mode="manager"]')
    p.locator("#sales-list button", has_text="Tagasta").first.click()
    p.locator('#modal-content button[aria-label^="Tagasta veel"]').first.click()
    p.fill("#refund-reason", "avamata pakk")
    p.fill("#approver-pin", "7351")
    expect(p.locator("#confirm-refund")).to_be_disabled()                   # the choice is never made for the cashier
    p.locator(".refund-disposition").select_option("restock")
    p.click("#confirm-refund")
    expect(p.locator("#refund-paid")).to_have_text("Välja 2,50 €")
    return item


def test_goods_returned_while_the_centre_is_down_go_back_to_stock(new_till, auth_server):
    """#48: the cashier says what became of the goods, also at a till that knows no warehouse."""
    item = return_a_sealed_pack(new_till, auth_server)
    auth_server.env["AXAR_POS_INPROCESS_WORKER"] = "1"                      # stock follows the sales, as in real use
    auth_server.start()

    def moved():
        return [(m.kind, m.qty_micro) for m in rows(auth_server, StockMovement) if m.item_id == item]
    until(lambda: len(moved()) == 2, 60)
    assert moved() == [("sale_consumption", -2_000_000), ("refund_restock", 1_000_000)]
    assert [x.disposition for x in rows(auth_server, RefundLine)] == ["restock"]
    assert [x.status for x in rows(auth_server, DeviceInbox)] == ["accepted"] * 3


def office_queue(page, auth_server):
    """OFFICE of the centre, at the entries that wait for a person."""
    o = page.context.new_page()
    errors = []
    o.on("pageerror", lambda e: errors.append(str(e)))
    o.goto(f"{auth_server.base}/office/")
    o.fill("#login-tenant", "demo")
    o.fill("#login-user", "owner")
    o.fill("#login-password", OWNER_PW)
    used = max(x.totp_last_step or 0 for x in rows(auth_server, Staff))      # one code logs in once; the set-up used the last one
    until(lambda: int(time.time()) // 30 >= used, 60)
    o.fill("#login-totp", auth.totp_at(auth_server.env["_TOTP"], max(used, int(time.time()) // 30) + 1))
    o.click("#login-submit")
    o.click("#office-tab-quarantine")
    return o, errors


def test_a_return_the_centre_cannot_put_back_is_accepted_as_money_in_office(new_till, auth_server):
    """#48: OFFICE made the product a recipe and the till, cut off, still sold it as a sealed pack. "Proovi uuesti"
    could never help. (Changed only after the sale, the return is simply put back: F107.)"""
    item = return_a_sealed_pack(new_till, auth_server)
    db = create_engine(auth_server.env["AXAR_POS_DATABASE_URL"])
    with Session(db) as s, s.begin():
        coffee = s.scalar(select(Product).where(Product.name == "Kohv"))
        now = datetime.now(timezone.utc)
        services.set_stock_mode(s, coffee.tenant_id, coffee, "none", None, now)
        inventory.set_recipe(s, coffee.tenant_id, product_id=coffee.id, output_item_id=None, lines=[(item, 1_000_000)],
                             yield_micro=1_000_000, valid_from=date(2026, 1, 1), now=now, today=now.date())
        s.flush()
        s.execute(text("UPDATE product_stock_settings SET since = '2026-01-01 00:00:00.000000'"))    # before the sale
    db.dispose()
    auth_server.start()
    until(lambda: len(rows(auth_server, DeviceInbox)) == 3, 60)
    assert [x.status for x in rows(auth_server, DeviceInbox)] == ["accepted", "accepted", "quarantined"]
    o, errors = office_queue(new_till, auth_server)
    row = o.locator("#quarantine-list .recon-row")
    expect(row).to_have_count(1)
    expect(row.locator(".q-money-lines")).to_have_text("1 × Kohv: kassas „Tagasi lattu“ (keskuses müüdud retseptitootena)")
    expect(row.locator(".q-retry")).to_have_count(0)                        # it could only fail again
    expect(row.locator(".q-money-only")).to_have_text("Võta vastu ainult rahana 2,50 €")
    if shot := os.environ.get("AXAR_SHOT"):
        o.screenshot(path=shot)
    o.set_viewport_size({"width": 360, "height": 740})
    assert o.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    row.locator(".q-money-only").click()
    expect(o.locator("#quarantine-list")).to_have_count(0)
    assert [(x.total_cents, x.cash_paid_cents) for x in rows(auth_server, Refund)] == [(250, 250)]
    assert [x.disposition for x in rows(auth_server, RefundLine)] == ["none"]
    [d] = rows(auth_server, DrawerSession)
    [there] = rows(new_till.srv, DrawerSession)
    assert (d.cash_sales_cents, d.cash_refunds_cents) == (there.cash_sales_cents, there.cash_refunds_cents) == (500, 250)
    assert errors == [], errors


def test_card_and_split_sales_made_while_the_centre_is_down_reach_it(new_till, auth_server):
    """2 coffees by card, then 2 more half by card and half in cash: nobody has to record anything by hand."""
    p = new_till
    enter(p, auth_server.enroll_code())
    login(p, "Kati", "4829")
    expect(p.locator("#cashier-name")).to_have_text("Kati")
    open_drawer(p)                                                          # 50,00
    auth_server.stop()
    add(p, "Kohv", 2)
    wait_quote(p)
    p.click("#card-button")
    p.click("#bill-confirm")
    expect(p.locator("#receipt")).to_contain_text("5,00")
    p.click("#next-customer")
    add(p, "Kohv", 2)
    wait_quote(p)
    p.click("#split-button")
    tender(p, "card", "2,50")
    expect(p.locator("#bill-payments")).to_contain_text("Kaart 2,50 €")
    tender(p, "cash", "2,50", tendered="5,00")
    expect(p.locator("#receipt")).to_contain_text("5,00")
    p.click("#next-customer")
    auth_server.start()
    until(lambda: len(rows(auth_server, DeviceInbox)) == 3, 60)
    assert [(x.status, x.reason) for x in rows(auth_server, DeviceInbox)] == [("accepted", None)] * 3
    assert sorted((x.payment_method, x.total_cents, x.cash_due_cents) for x in rows(auth_server, Sale)) == \
        [("card", 500, 0), ("mixed", 500, 250)]
    assert sorted((x.method, x.amount_cents) for x in rows(auth_server, Payment)) == [("card", 250), ("card", 500), ("cash", 250)]
    assert sorted(x.receipt_label for x in rows(auth_server, Sale)) == sorted(x.receipt_label for x in rows(p.srv, Sale))
    drawer_action(p, "menu-close-drawer")
    p.fill("#counted-input", "52,50")
    p.click("#close-next")
    p.click("#confirm-close")
    until(lambda: [d.status for d in rows(auth_server, DrawerSession)] == ["closed"])
    [d] = rows(auth_server, DrawerSession)
    assert (d.expected_cents, d.counted_cents, d.variance_cents) == (5250, 5250, 0)


def test_a_refund_to_the_card_while_the_centre_is_down_reaches_it(new_till, auth_server):
    """#48: two coffees by card, one given back to the card; the drawer never moves."""
    p = new_till
    enter(p, auth_server.enroll_code())
    login(p, "Mart", "7351")                                                # known on this till from now on
    expect(p.locator("#cashier-name")).to_have_text("Mart")
    lock(p)
    login(p, "Kati", "4829")
    expect(p.locator("#cashier-name")).to_have_text("Kati")
    open_drawer(p)
    auth_server.stop()
    add(p, "Kohv", 2)
    wait_quote(p)
    p.click("#card-button")
    p.click("#bill-confirm")
    expect(p.locator("#receipt")).to_contain_text("5,00")
    p.click("#next-customer")
    p.click('[data-mode="manager"]')
    p.locator("#sales-list button", has_text="Tagasta").first.click()
    p.locator('#modal-content button[aria-label^="Tagasta veel"]').first.click()
    p.fill("#refund-reason", "külm kohv")
    p.fill("#approver-pin", "7351")
    p.click("#confirm-refund")
    until(lambda: len(rows(p.srv, Refund)) == 1)
    auth_server.start()
    until(lambda: len(rows(auth_server, DeviceInbox)) == 3, 60)
    assert [(x.status, x.reason) for x in rows(auth_server, DeviceInbox)] == [("accepted", None)] * 3
    [r] = rows(auth_server, Refund)
    assert (r.payment_method, r.total_cents, r.card_refund_cents, r.cash_paid_cents) == ("card", 250, 250, 0)
    assert r.refund_label == rows(p.srv, Refund)[0].refund_label
    [d] = rows(auth_server, DrawerSession)
    assert (d.cash_refunds_cents, d.refund_count) == (0, 0)


def test_a_discount_above_the_limit_is_approved_in_office(new_till, auth_server):
    """#72: OFFICE lowered the limit while the centre could not be reached; the guest has paid. A till set up by a
    code gets no tables yet and only a table's bill has the discount button, so the test gives this till one."""
    p = new_till
    enter(p, auth_server.enroll_code())
    login(p, "Kati", "4829")
    expect(p.locator("#cashier-name")).to_have_text("Kati")
    open_drawer(p)                                                          # 50,00
    auth_server.stop()
    db = create_engine(p.srv.env["AXAR_POS_DATABASE_URL"])
    with Session(db) as s, s.begin():
        r = s.scalar(select(Register))
        s.add(DiningTable(tenant_id=r.tenant_id, location_id=r.location_id, code="L1", name="Laud 01"))
    with Session(db) as s:
        offline.set_offline_limit(s, tenant_id="demo", hours=72, actor="office", now=datetime.now(timezone.utc), discount_free_pct=50)
    db.dispose()
    p.click('[data-mode="tables"]')
    p.locator("#table-grid .table-card", has_text="Laud 01").click()
    add(p, "Kohv", 2)
    wait_quote(p)
    p.locator("#basket-items .discount-btn").click()
    p.locator('.discount-pcts [data-pct="50"]').click()
    p.locator('.discount-reasons [data-reason="COMPLAINT"]').click()
    p.click("#discount-save")
    wait_quote(p)
    expect(p.locator("#total")).to_have_text("2,50 €")
    p.click("#card-button")
    p.click("#bill-confirm")
    expect(p.locator("#receipt")).to_contain_text("Soodustus 50% heastamine")
    auth_server.start()
    until(lambda: len(rows(auth_server, DeviceInbox)) == 2, 60)
    assert [x.status for x in rows(auth_server, DeviceInbox)] == ["accepted", "quarantined"]
    o, errors = office_queue(p, auth_server)
    row = o.locator("#quarantine-list .recon-row")
    expect(row).to_have_count(1)
    expect(row.locator(".q-discount-lines")).to_have_text("2 × Kohv: −50 % (2,50 €), heastamine, andis Kati")
    expect(row.locator(".q-retry")).to_have_count(0)                        # it could only fail again
    if shot := os.environ.get("AXAR_SHOT"):
        o.screenshot(path=shot)
    o.set_viewport_size({"width": 360, "height": 740})
    assert o.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    db = create_engine(auth_server.env["AXAR_POS_DATABASE_URL"])
    with Session(db) as s:                                                  # another manager changes the limit; this list is still open
        offline.set_offline_limit(s, tenant_id="demo", hours=72, actor="office", now=datetime.now(timezone.utc), discount_free_pct=5)
    db.dispose()
    row.locator(".q-discounts").click()
    expect(o.get_by_text("Kinnitamist vajavad soodustused on vahepeal muutunud")).to_be_visible()
    expect(row).to_contain_text("üle piiri (5 %)")                          # the list was read again; nothing is recorded
    assert rows(auth_server, Sale) == []
    row.locator(".q-discounts").click()
    expect(o.locator("#quarantine-list")).to_have_count(0)
    [sale] = rows(auth_server, Sale)
    [line] = rows(auth_server, OrderLine)
    assert (sale.total_cents, sale.payment_method, sale.receipt_label) == (250, "card", rows(p.srv, Sale)[0].receipt_label)
    owner = next(x.id for x in rows(auth_server, Staff) if x.login == "owner")
    assert (line.discount_pct, line.discount_approved_by) == (50, owner)
    assert errors == [], errors


def test_a_sale_of_one_till_is_not_paid_back_at_another(new_till, auth_server):
    """The other till says so before a line or a PIN is asked. After office revokes the first till it may refund."""
    p = new_till
    enter(p, auth_server.enroll_code())
    login(p, "Kati", "4829")
    open_drawer(p)
    add(p, "Kohv")
    pay(p, "5,00")
    expect(p.locator("#change-due")).to_have_text("Tagasi 2,50 €")
    until(lambda: len(rows(auth_server, Sale)) == 1)
    out = subprocess.run([sys.executable, "-m", "axar_pos.cli", "enroll-code", "--tenant", "demo", "--location", "POOD1",
                          "--register", "KASSA2", "--name", "Kassa 2"], cwd=ROOT, env=auth_server.env, check=True,
                         capture_output=True, text=True)
    ctx = p.context.browser.new_context(viewport={"width": 390, "height": 844})
    q = ctx.new_page()
    errors = []
    q.on("pageerror", lambda e: errors.append(str(e)))
    q.goto(f"{auth_server.base}/one/")
    enter(q, out.stdout.strip().rsplit(" ", 1)[1])
    login(q, "Mart", "7351")
    expect(q.locator("#cashier-name")).to_have_text("Mart")
    q.click('[data-mode="manager"]')
    q.locator("#sales-list button", has_text="Tagasta").first.click()
    expect(q.locator("#refund-elsewhere")).to_contain_text("tagastatakse samas kassas")
    expect(q.locator("#confirm-refund")).to_have_count(0)
    assert q.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    [first] = [d for d in rows(auth_server, Device) if d.id == rows(auth_server, Sale)[0].device_id]
    r = httpx.post(f"{auth_server.base}/api/v1/admin/devices/{first.id}/revoke",
                   headers={"Authorization": f"Bearer {owner_token(auth_server)}"})
    assert r.status_code == 200, r.text
    q.reload()
    q.click('[data-mode="manager"]')
    q.locator("#sales-list button", has_text="Tagasta").first.click()
    expect(q.locator("#confirm-refund")).to_be_visible()
    expect(q.locator("#refund-elsewhere")).to_have_count(0)
    assert errors == [], errors
    ctx.close()


def test_a_till_revoked_in_office_stops_selling_with_the_cashier_signed_in(new_till, auth_server):
    p = new_till
    enter(p, auth_server.enroll_code())
    login(p, "Kati", "4829")
    open_drawer(p)
    add(p, "Kohv")
    pay(p, "5,00")
    expect(p.locator("#change-due")).to_have_text("Tagasi 2,50 €")
    until(lambda: len(rows(auth_server, Sale)) == 1)
    r = httpx.post(f"{auth_server.base}/api/v1/admin/devices/{rows(auth_server, Sale)[0].device_id}/revoke",
                   headers={"Authorization": f"Bearer {owner_token(auth_server)}"})
    assert r.status_code == 200, r.text
    p.click("#next-customer")
    add(p, "Kohv")
    pay(p, "5,00")                                                          # the till has not heard yet: this one goes through
    expect(p.locator("#change-due")).to_have_text("Tagasi 2,50 €")
    until(lambda: rows(p.srv, EdgeSyncState)[0].offline_limit_hours < 0)
    p.reload()
    banner = p.locator("#offline-banner")
    expect(banner).to_contain_text("Juht on selle kassa kontoris tühistanud")
    expect(banner).to_contain_text("saatmata 1 kirjet")
    p.set_viewport_size({"width": 360, "height": 740})
    assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    p.set_viewport_size({"width": 1024, "height": 768})
    add(p, "Kohv")
    pay(p, "5,00")
    expect(p.locator("#modal-content")).to_contain_text("Siin ei saa enam müüa")
    assert len(rows(p.srv, Sale)) == 2 and len(rows(auth_server, Sale)) == 1


def test_signed_published_layout_is_used_by_the_real_offline_till_after_restart(new_till,auth_server):
    p = new_till
    pid = next(x.id for x in rows(auth_server,Product) if x.name=='Kohv')
    loc=rows(auth_server,Register)[0].location_id
    url=f'{auth_server.base}/api/v1/catalog/menu/{loc}'
    o=p.context.new_page()
    o.goto(f"{auth_server.base}/office/")
    o.fill("#login-tenant","demo")
    o.fill("#login-user","owner")
    o.fill("#login-password",OWNER_PW)
    o.fill("#login-totp",auth.totp_at(auth_server.env["_TOTP"],int(time.time())//30+1))
    with o.expect_response(lambda r:r.url.endswith('/api/v1/auth/login') and r.request.method=='POST') as logged:
        o.click("#login-submit")
    assert logged.value.status==200,logged.value.text()
    headers={'Authorization':f'Bearer {logged.value.json()["token"]}'}
    doc={'groups':[{'key':'g','label':'Kuumad joogid'}],
         'placements':[{'key':'coffee','group_key':'g','product_id':pid,'label':'Kohv esimene'}]}
    r=httpx.put(url,json={'expected_version':0,'layout':doc},headers=headers); assert r.status_code==200,r.text
    r=httpx.post(url+'/publish',json={'version':1},headers=headers); assert r.status_code==200,r.text
    enter(p,auth_server.enroll_code()); login(p,'Kati','4829')
    expect(p.locator('#menu-revision')).to_contain_text('versioon 1',timeout=60_000)
    expect(p.locator('#product-grid .product')).to_have_count(1)
    expect(p.locator('#product-grid .product-name')).to_have_text('Kohv esimene')
    open_drawer(p)
    def applied(revision):
        rr=httpx.get(url,headers=headers)
        return rr.status_code==200 and any(d['revision']==revision for d in rr.json()['device_acks'])
    until(lambda: applied(1),60)
    p.srv.stop()  # publication cannot reach the stopped edge yet.
    doc['placements'][0]['label']='Kohv teine'
    r=httpx.put(url,json={'expected_version':1,'layout':doc},headers=headers); assert r.status_code==200,r.text
    r=httpx.post(url+'/publish',json={'version':2},headers=headers); assert r.status_code==200,r.text
    assert applied(1) and not applied(2)
    o.click('#office-tab-menu')
    expect(o.locator('#menu-device-acks')).to_contain_text('Vanem versioon kinnitatud')
    expect(o.locator('#menu-device-acks')).to_contain_text('v1')
    o.fill('#menu-group-label','Salvestamata nimi')
    p.srv.start()
    p.click('#lock-button'); p.reload()
    login(p,'Kati','4829')
    expect(p.locator('#menu-revision')).to_contain_text('versioon 2',timeout=60_000)
    until(lambda:applied(2),60)
    o.click('#menu-fold-devices > summary'); o.click('#menu-acks-refresh')
    expect(o.locator('#menu-device-acks')).to_contain_text('Avaldatud versioon kinnitatud')
    expect(o.locator('#menu-device-acks')).to_contain_text('v2')
    expect(o.locator('#menu-group-label')).to_have_value('Salvestamata nimi')
    # The latest comparison remains even when a new draft edit redraws the view.
    o.click('#menu-add-group')
    expect(o.locator('#menu-device-acks')).to_contain_text('Avaldatud versioon kinnitatud')
    expect(o.locator('#menu-device-acks')).to_contain_text('v2')
    o.close()
    expect(p.locator('#product-grid .product-name')).to_have_text('Kohv teine')
    auth_server.stop(); p.srv.stop(); p.srv.start()
    p.click('#lock-button'); p.reload(); login(p,'Kati','4829')
    expect(p.locator('#menu-revision')).to_contain_text('versioon 2')
    expect(p.locator('#product-grid .product-name')).to_have_text('Kohv teine')
    p.locator('#product-grid [data-placement="coffee"]').click()
    pay(p,'5,00')
    expect(p.locator('#change-due')).to_have_text('Tagasi 2,50 €')
    assert [x.total_cents for x in rows(p.srv,Sale)]==[250]
    auth_server.start()
    until(lambda:len(rows(auth_server,Sale))==1,60)
    assert [x.total_cents for x in rows(auth_server,Sale)]==[250]


def test_large_offline_receipt_group_proof_is_visible_after_reconnect(new_till,auth_server):
    """Real browser, signed catalogue, offline sale, independent background
    supplement, real Office login and group report. Only synthetic catalogue
    setup uses SQL to reach the valid legacy depth/escaping boundary: twelve
    products in groups 64 deep make one entry longer than 150 000 characters."""
    from axar_pos.models import ProductGroup, SaleGroupProof, SaleLine, SyncOutbox
    p=new_till
    db=create_engine(auth_server.env["AXAR_POS_DATABASE_URL"])
    with Session(db) as s,s.begin():
        products=list(s.scalars(select(Product).where(Product.name.in_(["Kohv","Tee"])).order_by(Product.id)))
        assert len(products)==2
        more=[Product(tenant_id=products[0].tenant_id,sku=f"LISA{n:02d}",name=f"Lisatoode {n:02d}",price_cents=100) for n in range(10)]
        s.add_all(more);s.flush();products+=more
        names=[x.name for x in products]
        total=sum(x.price_cents for x in products)
        for k,prod in enumerate(products):
            parent=None
            for i in range(64):
                g=ProductGroup(tenant_id=prod.tenant_id,parent_id=parent,
                               name=(f"Katse{k} " if i==0 else "")+chr(92)*(90 if i==0 else 99)+str(i%10))
                s.add(g);s.flush();parent=g.id
            prod.group_id=parent
    db.dispose()
    enter(p,auth_server.enroll_code())
    login(p,"Kati","4829")
    open_drawer(p)
    auth_server.stop()
    # Real catalogue already reached this device at enrolment.
    for name in names:
        add(p,name)
    pay(p,"20,00")
    expect(p.locator("#receipt")).to_be_visible()
    [local]=rows(p.srv,Sale)
    assert local.total_cents==total
    assert len(rows(p.srv,SaleLine))==12
    assert all(x.reporting_group_path for x in rows(p.srv,SaleLine))
    out=next(x for x in rows(p.srv,SyncOutbox) if x.entry_type=="sale")
    assert out.group_proof_status=="pending" and "reporting_group_paths" not in out.payload
    # Restart local node while centre still down; background proof queue is durable.
    p.srv.stop();p.srv.start()
    auth_server.start()
    until(lambda:len(rows(auth_server,SaleGroupProof))==12,90)
    until(lambda:any(x.group_proof_status=="acked" for x in rows(p.srv,SyncOutbox)),60)
    assert [x.total_cents for x in rows(auth_server,Sale)]==[total]
    assert all(x.reporting_group_path is None for x in rows(auth_server,SaleLine))
    o=p.context.new_page()
    errors=[]
    o.on("pageerror",lambda e: errors.append(str(e)))
    o.goto(f"{auth_server.base}/office/")
    o.fill("#login-tenant","demo")
    o.fill("#login-user","owner")
    o.fill("#login-password",OWNER_PW)
    o.fill("#login-totp",auth.totp_at(auth_server.env["_TOTP"],int(time.time())//30+1))
    o.click("#login-submit")
    o.click("#office-tab-sales")
    o.click("#sales-by-group")
    expect(o.locator("#sales-table tbody tr")).to_have_count(12)
    expect(o.locator("#sales-table")).to_contain_text("Katse0")
    expect(o.locator("#sales-table")).to_contain_text("Katse1")
    assert o.locator("#sales-table small").filter(has_text="Hilisem rühmatõend").count()==12
    expect(o.locator("#sales-table")).not_to_contain_text("Rühm teadmata")
    assert errors==[]
    o.close()
