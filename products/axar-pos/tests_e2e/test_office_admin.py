"""#60 P0-2: office screens in the real browser against a real server.

1. Reconciliation: a real day shows every rule; a register changed behind the
   application turns exactly its row red; the sale trace shows the chain.
2. POS settings: the manager changes the offline limit 72 h -> 24 h; the
   central server keeps it (the till receives it on its next contact:
   tests/test_offline_limit.py::test_manager_sets_the_limit_and_the_till_gets_it_on_the_next_contact).
3. Offline review queue: a real till (edge node, own SQLite) syncs a sale
   while the central drawer is closed -> quarantined; the manager opens the
   drawer and presses "Proovi uuesti" -> applied exactly once.
"""

from __future__ import annotations

import os
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import expect
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from axar_pos import reconcile

from axar_pos import offline, services
from axar_pos.api import create_app
from axar_pos.config import Settings
from axar_pos.db import seed_demo
from axar_pos.models import PriceVersion, Product
from axar_pos.sync_agent import SyncAgent
from conftest import HEADERS, Server

MANAGER = {**HEADERS, "X-Role": "manager"}


@pytest.fixture
def office(browser, tmp_path):
    srv = Server(tmp_path, {"AXAR_POS_INPROCESS_WORKER": "1"})
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    p = ctx.new_page()
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.srv = srv
    yield p
    assert errors == [], errors
    ctx.close()
    srv.stop()


def post(srv, path, body, key=True):
    h = {**MANAGER, **({"Idempotency-Key": str(uuid.uuid4())} if key else {})}
    r = httpx.post(f"{srv.base}{path}", json=body, headers=h, timeout=5)
    assert r.status_code in (200, 201), r.text
    return r.json()


def registers(srv):
    return {r["code"]: r["id"] for r in srv.api("/api/v1/registers")}


def open_office(p):
    """#76: the office is its own application at /office/ (demo identity here)."""
    p.goto(f"{p.srv.base}/office/")
    p.wait_for_selector("#office-tab-recon", state="attached")


def test_reconciliation_screen_names_a_tampered_register_and_traces_a_sale(office):
    p, srv = office, office.srv
    reg = registers(srv)["KASSA1"]
    drawer = post(srv, "/api/v1/drawer/open", {"register_id": reg, "opening_float_cents": 5000}, key=False)
    pid = srv.api("/api/v1/products")[0]["id"]
    sale = post(srv, "/api/v1/sales/cash", {"register_id": reg, "lines": [{"product_id": pid, "quantity": 2}],
                                            "tendered_cents": 5000})
    open_office(p)
    p.click("#office-tab-recon")
    p.click("#recon-run")
    rows = p.locator("#recon-list .recon-row")
    expect(rows).to_have_count(len(reconcile.RULES))
    expect(p.locator("#recon-list .recon-row.fail")).to_have_count(0)
    expect(p.locator('[data-check="R1.drawer_cash"]')).to_have_class("recon-row ok")

    con = sqlite3.connect(srv.env["AXAR_POS_DATABASE_URL"].removeprefix("sqlite:///"))
    con.execute("UPDATE drawer_sessions SET cash_sales_cents = cash_sales_cents + 100 WHERE id = ?", (drawer["id"],))
    con.commit()
    con.close()
    p.click("#recon-run")
    expect(p.locator("#recon-list .recon-row.fail")).to_have_count(1)
    bad = p.locator('[data-check="R1.drawer_cash"]')
    expect(bad).to_have_class("recon-row fail")
    expect(bad).to_contain_text("VIGA")
    bad.locator("summary").click()
    expect(bad.locator(".recon-detail")).to_contain_text(f'"drawer_id":{drawer["id"]}')

    p.fill("#trace-sale-id", sale["id"])
    p.click("#trace-run")
    trace = p.locator("#trace-list")
    expect(trace).to_contain_text("kassa KASSA1")
    expect(trace).to_contain_text("pos.sale.completed")
    p.fill("#trace-sale-id", "no-such-sale")
    p.click("#trace-run")
    expect(p.locator("#trace-out")).to_contain_text("Sellist müüki ei leitud")


def test_manager_sets_the_offline_limit_in_the_settings_screen(office):
    p, srv = office, office.srv
    open_office(p)
    p.click("#office-tab-settings")
    expect(p.locator("#offline-limit")).to_have_value("72")
    p.fill("#offline-limit", "73")
    p.click("#settings-save")
    expect(p.locator("#settings-msg")).to_contain_text("1–72")
    p.fill("#offline-limit", "24")
    p.click("#settings-save")
    expect(p.locator("#settings-msg")).to_contain_text("Salvestatud: 24 h")
    got = httpx.get(f"{srv.base}/api/v1/admin/pos-settings", headers=MANAGER, timeout=5).json()
    assert got["offline_limit_hours"] == 24
    open_office(p)
    p.click("#office-tab-settings")
    expect(p.locator("#offline-limit")).to_have_value("24")


def test_owner_sets_the_discount_limit_in_the_settings_screen(office):
    p, srv = office, office.srv
    open_office(p)
    p.click("#office-tab-settings")
    expect(p.locator("#discount-free-pct")).to_have_value("10")
    p.fill("#discount-free-pct", "150")
    p.click("#settings-save")
    expect(p.locator("#settings-msg")).to_contain_text("0–100")
    p.fill("#discount-free-pct", "0")
    p.click("#settings-save")
    expect(p.locator("#settings-msg")).to_contain_text("soodustus ilma juhatajata kuni 0 %")
    got = httpx.get(f"{srv.base}/api/v1/admin/pos-settings", headers=MANAGER, timeout=5).json()
    assert got["discount_free_pct"] == 0


def test_owner_sets_both_refund_limits_in_the_settings_screen(office):
    """Manager-less refunds need both limits; the screen says which rule is in force."""
    p, srv = office, office.srv
    open_office(p)
    p.click("#office-tab-settings")
    expect(p.locator("#refund-free")).to_have_value("0,00")
    expect(p.locator("#refund-free-staff")).to_have_value("0,00")
    p.fill("#refund-free", "5,00")
    p.click("#settings-save")
    expect(p.locator("#settings-msg")).to_contain_text("iga tagastus juhataja kinnitusega")   # staff budget still 0
    p.fill("#refund-free-staff", "20000")
    p.click("#settings-save")
    expect(p.locator("#settings-msg")).to_contain_text("0,00–10000,00")
    p.fill("#refund-free-staff", "30,00")
    p.click("#settings-save")
    expect(p.locator("#settings-msg")).to_contain_text("kuni 5,00 € tšeki ja 30,00 € töötaja kohta 24 h jooksul")
    got = httpx.get(f"{srv.base}/api/v1/admin/pos-settings", headers=MANAGER, timeout=5).json()
    assert (got["refund_free_cents"], got["refund_free_staff_cents_24h"]) == (500, 3000)
    open_office(p)
    p.click("#office-tab-settings")
    expect(p.locator("#refund-free-staff")).to_have_value("30,00")


@pytest.fixture
def till(tmp_path):
    """A real edge node: own SQLite, same demo catalog, AXAR_POS_EDGE_DEVICE_ID."""
    settings = Settings(database_url=f"sqlite:///{tmp_path / 'till.db'}", demo_identity=True,
                        edge_device_id="e2e-till")
    app = create_app(settings)
    seed_demo(app.state.session_factory)
    with app.state.session_factory() as s:
        offline.record_contact(s, tenant_id="demo", device_id="e2e-till", now=settings.clock(), limit_hours=72)
    with TestClient(app) as c:
        c.app_ = app
        c.settings = settings
        yield c
    app.state.engine.dispose()


def shift_without_entry(till, reg):
    """A shift opened before shifts were journaled (#252): the centre does not know it, so its sale waits."""
    with till.app_.state.session_factory() as s:
        services.open_drawer(s, "demo", reg, "kassa1", 0, till.settings.clock())


def test_a_shift_that_waits_is_named_and_opened_after_the_old_one_is_closed(office, till):
    p, srv = office, office.srv
    reg = next(r["id"] for r in till.get("/api/v1/registers", headers=HEADERS).json() if r["code"] == "KASSA1")
    old = post(srv, "/api/v1/drawer/open", {"register_id": registers(srv)["KASSA1"], "opening_float_cents": 100}, key=False)
    d = till.post("/api/v1/drawer/open", json={"register_id": reg, "opening_float_cents": 5000}, headers=HEADERS).json()
    assert till.post(f"/api/v1/drawer/{d['id']}/movements", headers={**HEADERS, "Idempotency-Key": "e2e-move-1"},
                     json={"direction": "out", "amount_cents": 700, "reason_code": "OTHER",
                           "reason_text": "Pangakott"}).status_code == 201

    def send(body):
        resp = httpx.post(f"{srv.base}/api/v1/sync/push", json=body, headers=HEADERS, timeout=5)
        return resp.status_code, resp.json()
    SyncAgent(till.app_.state.session_factory, "demo", "e2e-till", send, till.settings.clock).run_until_idle()
    open_office(p)
    p.click("#office-tab-quarantine")
    rows = p.locator("#quarantine-list .recon-row")
    expect(rows).to_have_count(2)
    expect(rows.nth(0)).to_contain_text("Vahetuse avamine · väidetud kassa KASSA1 · algraha 50,00 € (kassa väide)")
    expect(rows.nth(1)).to_contain_text("Sularaha väljamakse · väidetud kassa KASSA1 · summa 7,00 € (kassa väide)")
    post(srv, f"/api/v1/drawer/{old['id']}/close", {"counted_cents": 100}, key=False)
    rows.first.locator(".q-retry").click()
    expect(rows).to_have_count(1)
    rows.first.locator(".q-retry").click()
    expect(p.locator("#quarantine-list")).to_have_count(0)
    now = srv.api(f"/api/v1/registers/{registers(srv)['KASSA1']}/drawer")["drawer"]
    assert (now["opening_float_cents"], now["cash_out_cents"], now["expected_cents"]) == (5000, 700, 4300)


def test_quarantined_till_entry_is_retried_once_from_the_review_screen(office, till):
    p, srv = office, office.srv
    reg = next(r["id"] for r in till.get("/api/v1/registers", headers=HEADERS).json() if r["code"] == "KASSA1")
    pid = till.get("/api/v1/products", headers=HEADERS).json()[0]["id"]
    shift_without_entry(till, reg)
    r = till.post("/api/v1/sales/cash", json={"register_id": reg, "lines": [{"product_id": pid, "quantity": 1}],
                                              "tendered_cents": 1000},
                  headers={**HEADERS, "Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text

    def send(body):
        resp = httpx.post(f"{srv.base}/api/v1/sync/push", json=body, headers=HEADERS, timeout=5)
        return resp.status_code, resp.json()

    agent = SyncAgent(till.app_.state.session_factory, "demo", "e2e-till", send, till.settings.clock)
    agent.run_until_idle()                                     # central drawer closed -> quarantined

    open_office(p)
    p.click("#office-tab-quarantine")
    rows = p.locator("#quarantine-list .recon-row")
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("Müük")
    expect(rows.first).to_contain_text("drawer")
    rows.first.locator(".q-retry").click()                     # cause not fixed yet: still refused
    expect(rows.first).to_contain_text("still cannot be applied")
    rows.first.locator(".q-dismiss").click()                   # dismiss needs a reason
    expect(rows.first).to_contain_text("vähemalt 5 märki")

    central_reg = registers(srv)["KASSA1"]
    post(srv, "/api/v1/drawer/open", {"register_id": central_reg, "opening_float_cents": 0}, key=False)
    rows.first.locator(".q-retry").click()
    expect(p.locator("#office-body")).to_contain_text("Läbivaatust ootavaid kirjeid pole")
    sales = srv.api("/api/v1/sales")
    assert len(sales) == 1                                      # applied exactly once
    rep = httpx.get(f"{srv.base}/api/v1/admin/reconciliation", headers=MANAGER, timeout=5).json()
    assert rep["ok"], rep
    r13 = next(c for c in rep["checks"] if c["check"] == "R13.offline_sync")
    assert r13["status"] == "ok" and r13["checked"] == 1

def test_dismissed_cash_claim_stays_visible_and_reconciliation_is_incomplete(office, till):
    p, srv = office, office.srv
    reg = next(r["id"] for r in till.get("/api/v1/registers", headers=HEADERS).json() if r["code"] == "KASSA1")
    pid = till.get("/api/v1/products", headers=HEADERS).json()[0]["id"]
    shift_without_entry(till, reg)
    r = till.post("/api/v1/sales/cash", json={"register_id": reg, "lines": [{"product_id": pid, "quantity": 1}],
                                              "tendered_cents": 1000},
                  headers={**HEADERS, "Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text
    def send(body):
        resp = httpx.post(f"{srv.base}/api/v1/sync/push", json=body, headers=HEADERS, timeout=5)
        return resp.status_code, resp.json()
    SyncAgent(till.app_.state.session_factory, "demo", "e2e-till", send, till.settings.clock).run_until_idle()
    open_office(p)
    p.click("#office-tab-quarantine")
    rows = p.locator("#quarantine-list .recon-row")
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("kassa väide")
    expect(rows.first).to_contain_text("kinnitamata")
    rows.first.locator(".q-note").fill("Raha loendamine veel pooleli")
    rows.first.locator(".q-dismiss").click()
    expect(rows.first).to_contain_text("Tagasi lükatud · raha vajab kontrolli")
    expect(rows.first).to_contain_text("Raha loendamine veel pooleli")
    expect(rows.first.locator(".q-retry")).to_have_count(0)
    p.click("#office-tab-recon")
    p.click("#recon-run")
    r13 = p.locator('[data-check="R13.offline_sync"]')
    expect(r13).to_have_class("recon-row warning")
    expect(r13).to_contain_text("Tagasilükkamine ei tõenda raha liikumist")
    r13.get_by_role("button", name="Vaata võrguühenduseta kirjeid").click()
    expect(rows.first).to_contain_text("Tagasi lükatud")
    assert srv.api("/api/v1/sales") == []


def test_day_closing_keeps_unassigned_cash_claim_and_offsetting_drawer_variances_visible(office, till):
    p, srv = office, office.srv
    reg = next(r["id"] for r in till.get("/api/v1/registers", headers=HEADERS).json() if r["code"] == "KASSA1")
    pid = till.get("/api/v1/products", headers=HEADERS).json()[0]["id"]
    shift_without_entry(till, reg)
    r = till.post("/api/v1/sales/cash", json={"register_id": reg, "lines": [{"product_id": pid, "quantity": 1}],
                                              "tendered_cents": 1000},
                  headers={**HEADERS, "Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text
    claim = r.json()["cash_due_cents"]
    assert claim > 0
    def send(body):
        resp = httpx.post(f"{srv.base}/api/v1/sync/push", json=body, headers=HEADERS, timeout=5)
        return resp.status_code, resp.json()
    SyncAgent(till.app_.state.session_factory, "demo", "e2e-till", send, till.settings.clock).run_until_idle()
    open_office(p)
    p.click("#office-tab-quarantine")
    row = p.locator("#quarantine-list .recon-row").first
    row.locator(".q-note").fill("Sõltumatu loendus vajalik")
    row.locator(".q-dismiss").click()
    expect(row).to_contain_text("Tagasi lükatud")
    regs = registers(srv)
    d1 = post(srv, "/api/v1/drawer/open", {"register_id": regs["KASSA1"], "opening_float_cents": 0}, key=False)
    d2 = post(srv, "/api/v1/drawer/open", {"register_id": regs["KASSA2"], "opening_float_cents": claim}, key=False)
    p.click("#office-tab-shifts")
    place = p.locator("#z-section .z-place").first
    expect(place).to_contain_text("Sularaha loendamata")
    expect(place).to_contain_text("määramata seadmete rahakirjeid: 1")
    loc = place.get_attribute("data-location")
    p.click(f"#z-preview-{loc}")
    expect(p.locator("#closing-report")).to_contain_text("eelvaade")
    # Count one drawer; the other is still unknown. Aggregate variance cannot
    # pretend that an uncounted shift is zero.
    post(srv, f"/api/v1/drawer/{d1['id']}/close", {"counted_cents": claim}, key=False)
    p.click("#office-tab-shifts")
    expect(place).to_contain_text("Sularaha loendamata")
    post(srv, f"/api/v1/drawer/{d2['id']}/close", {"counted_cents": 0}, key=False)
    p.click("#office-tab-shifts")
    expect(place).to_contain_text("2 kassavahetus(t) erinevusega")
    expect(place).to_contain_text("vahe 0,00 €")
    p.click(f"#z-close-{loc}")
    expect(p.locator(f"#z-confirm-{loc}")).to_be_visible()
    p.click(f"#z-confirm-{loc}")
    expect(place).to_contain_text("Z1 tehtud")
    expect(place).to_have_class("z-place recon-row warning")
    expect(place).to_contain_text("2 kassavahetus(t) erinevusega")
    expect(place).to_contain_text("määramata seadmete rahakirjeid: 1")
    expect(place).to_contain_text("ei ole valitud päeva kinnitatud käive")
    z = httpx.get(f"{srv.base}/api/v1/admin/day-closures", headers=MANAGER, timeout=5).json()[0]
    assert z["report"]["variance_cents"] == 0
    assert {d["variance_cents"] for d in z["report"]["shifts"]} == {claim, -claim}
    assert "offline_review" not in z["report"]
    place.get_by_role("button", name="Vaata rahakirjeid").click()
    expect(row).to_contain_text("Tagasi lükatud")
    assert srv.api("/api/v1/sales") == []
    assert httpx.get(f"{srv.base}/api/v1/admin/day-closures/{z['id']}", headers=MANAGER, timeout=5).json() == z


def test_a_sale_at_an_earlier_price_is_accepted_from_the_review_screen(office, till):
    """The new price is older than a till may work without a line, so the centre asks a manager."""
    p, srv = office, office.srv
    reg = next(r["id"] for r in till.get("/api/v1/registers", headers=HEADERS).json() if r["code"] == "KASSA1")
    product = till.get("/api/v1/products", headers=HEADERS).json()[0]
    old, new = product["price_cents"], product["price_cents"] + 50
    db = create_engine(srv.env["AXAR_POS_DATABASE_URL"])
    with Session(db) as s, s.begin():
        then = datetime.now(timezone.utc) - timedelta(hours=100)
        pid = s.scalar(select(Product.id).where(Product.tenant_id == "demo", Product.sku == product["sku"]))
        for cents, at in ((old, then - timedelta(days=30)), (new, then)):
            s.add(PriceVersion(id=str(uuid.uuid4()), tenant_id="demo", product_id=pid, price_cents=cents, valid_from=at, status="approved",
                               created_by="a", created_at=at, decided_by="b", decided_at=at))
    db.dispose()
    assert till.post("/api/v1/drawer/open", json={"register_id": reg, "opening_float_cents": 0}, headers=HEADERS).status_code == 201
    r = till.post("/api/v1/sales/cash", json={"register_id": reg, "lines": [{"product_id": product["id"], "quantity": 2}],
                                              "tendered_cents": 5000}, headers={**HEADERS, "Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text

    def send(body):
        resp = httpx.post(f"{srv.base}/api/v1/sync/push", json=body, headers=HEADERS, timeout=5)
        return resp.status_code, resp.json()
    SyncAgent(till.app_.state.session_factory, "demo", "e2e-till", send, till.settings.clock).run_until_idle()

    def euro(cents):
        return f"{cents // 100},{cents % 100:02d} €"
    open_office(p)
    p.click("#office-tab-quarantine")
    rows = p.locator("#quarantine-list .recon-row")
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("Kassa müüs varem kinnitatud hinnaga")
    expect(rows.first.locator(".q-older-lines")).to_have_text(f"2 × {product['name']}: {euro(old)} (uus hind {euro(new)})")
    expect(rows.first.locator(".q-retry")).to_have_count(0)              # it could only fail again
    if shot := os.environ.get("AXAR_SHOT"):
        p.screenshot(path=shot)
    accept = rows.first.locator(".q-older-price")
    expect(accept).to_have_text(f"Võta vastu {euro(2 * old)}")
    accept.click()
    expect(p.locator("#quarantine-list")).to_have_count(0)
    assert [x["total_cents"] for x in srv.api("/api/v1/sales")] == [2 * old]
    now = srv.api(f"/api/v1/registers/{registers(srv)['KASSA1']}/drawer")["drawer"]
    assert now["expected_cents"] == till.get(f"/api/v1/registers/{reg}/drawer", headers=HEADERS).json()["drawer"]["expected_cents"]
