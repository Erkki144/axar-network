"""#81 O2b: signed staff permission snapshots, till and centre together.

The centre runs with real OFFICE and PIN identity; the till is a second app on
its own SQLite, joined by the real sync agent. Money is only ever simulated.
Forged entries are built by hand: a till that lies about who, what or when.
Not claimed: that the person at the till IS the named one (PIN on the till)."""

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from test_auth import TEST_KEY, open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_migration_late_cost_shares import PG_ONLY, _migrate
from test_offline_device_binding import _digest, _documents, _push, _sale_payload, _wire

from axar_pos import authority, journal, services
from axar_pos.api import create_app
from axar_pos.config import Settings
from axar_pos.db import bind_tenant
from axar_pos.edge_login import credential
from axar_pos.models import (DeviceInbox, DeviceJournalEntry, EdgeSyncState, Location, PermissionSnapshot, Product,
                             Register, Sale, Staff, SyncOutbox, Tenant)
from axar_pos.sync_agent import SyncAgent
from conftest import SalesOnlyTill

PUBLIC = authority.public_key(TEST_KEY)


class Till:
    """The till's own node, set up for the enrolled device of ``shop``."""

    def __init__(self, shop, tmp_path, public=PUBLIC):
        self.shop, self.clock, self.up = shop, shop["w"].clock, True
        self.device = shop["till"].get("/api/v1/auth/me").json()["device_id"]
        self.settings = Settings(database_url=f"sqlite:///{tmp_path / 'till.db'}", demo_identity=True, clock=self.clock,
                                 edge_device_id=self.device, central_public_key=public)
        self.app = create_app(self.settings)
        self.f = self.app.state.session_factory
        with self.f.begin() as s:
            s.add(Tenant(id="t-a", name="Kassa"))
            s.flush()
            loc = Location(tenant_id="t-a", code="L1", name="L1")
            s.add_all([loc, Product(tenant_id="t-a", sku="KOHV", name="Kohv", price_cents=250)])
            s.flush()
            s.add(Register(tenant_id="t-a", location_id=loc.id, code="L1R1", name="Kassa"))
        self.session = shop["till"]
        self.agent = SyncAgent(self.f, "t-a", self.device, self.send, self.clock, central_public_key=public)
        self.tamper = lambda data: data

    def send(self, body):
        if not self.up:
            raise ConnectionError("offline")
        r = self.session.post("/api/v1/sync/push", body)
        return r.status_code, self.tamper(r.json()) if r.status_code == 200 else None

    def contact(self):
        self.clock.at += timedelta(minutes=6)
        return self.agent.run_until_idle()

    def as_staff(self, staff_id):
        api = SalesOnlyTill(self.http, "t-a", staff_id)
        api.app = self.app
        return api

    def version(self):
        with self.f() as s:
            return authority.current_version(s, "t-a", self.device)

    def refund(self, sale_id, cashier, approver, key="refund-0001"):
        with self.f() as s:
            return services.create_cash_refund(
                s, tenant_id="t-a", register_id=1, cashier_id=cashier, role="manager", sale_id=sale_id,
                idempotency_key=key, lines=[services.RefundLineRequest(1, 1)], reason="klient tagastas",
                settings=self.settings, now=self.clock(), approved_by=approver)[0].id

    def outbox(self):
        with self.f() as s:
            return list(s.scalars(select(SyncOutbox).order_by(SyncOutbox.seq)))


@pytest.fixture
def till(shop, tmp_path):
    t = Till(shop, tmp_path)
    with TestClient(t.app) as c:
        t.http = c
        yield t
    t.app.state.engine.dispose()


def inbox(shop):
    with shop["w"].app.state.session_factory() as s:
        bind_tenant(s, "t-a")
        return list(s.scalars(select(DeviceInbox).order_by(DeviceInbox.seq)))


def snapshots(shop):
    with shop["w"].app.state.session_factory() as s:
        bind_tenant(s, "t-a")
        return [json.loads(x.body) for x in s.scalars(select(PermissionSnapshot).order_by(PermissionSnapshot.version))]


def ready(till):
    """First contact, both drawers open, one cashier signed on."""
    assert till.contact()[-1].detail == "heartbeat"
    kati = till.as_staff(till.shop["cashier"])
    kati.open_drawer(10_000, register="L1R1")
    open_drawer(till.shop["till"], till.shop["reg"], 10_000)
    return kati


# ------------------------------------------------------- till and centre together


def test_offline_sale_and_approved_refund_arrive_once_with_the_right_people(till, shop):
    kati = ready(till)
    till.up = False
    sale = kati.sell([("KOHV", 2)], 1000, register="L1R1")
    assert sale.status_code == 201, sale.text
    till.clock.at += timedelta(hours=5)
    till.refund(sale.json()["id"], shop["cashier"], shop["manager"])
    assert till.agent.run_once().state == "retry"
    till.up = True
    # the centre's PIN session of that morning has ended; the person unlocks the till again
    till.session = shop["w"].till(shop["dev"], shop["cashier"], "4829")
    till.contact()
    assert [x.status for x in till.outbox()] == ["acked", "acked"]
    assert {json.loads(x.payload)["authority_version"] for x in till.outbox()} == {till.version()}
    [s], [r] = _documents(shop["w"])
    assert (s.cashier_id, s.total_cents) == (shop["cashier"], 500)
    assert (r.cashier_id, r.approved_by, r.total_cents) == (shop["cashier"], shop["manager"], 250)
    till.contact()
    assert [len(x) for x in _documents(shop["w"])] == [1, 1]


def test_the_till_refuses_people_the_snapshot_does_not_allow_and_records_nothing(till, shop):
    ready(till)
    for who in (shop["cook"], "nobody-known-centrally"):
        r = till.as_staff(who).sell([("KOHV", 1)], 1000, register="L1R1")
        assert r.status_code == 403 and r.json()["error"] == "authority_denied"
    with till.f() as s:
        assert s.scalars(select(Sale)).all() == [] and s.scalars(select(DeviceJournalEntry)).all() == []


def test_deactivation_reaches_the_till_at_the_next_contact(till, shop):
    kati = ready(till)
    first = till.version()
    other = shop["w"].staff(shop["adm"], "Mari", [("cashier", shop["loc"])], "5829")
    assert shop["adm"].post(f"/api/v1/admin/staff/{shop['cashier']}/deactivate").status_code == 200
    assert kati.sell([("KOHV", 1)], 1000, register="L1R1").status_code == 201      # the till cannot know yet
    till.session = shop["w"].till(shop["dev"], other, "5829")
    till.contact()
    assert till.version() > first
    r = kati.sell([("KOHV", 1)], 1000, register="L1R1")
    assert r.status_code == 403 and r.json()["error"] == "authority_denied"
    assert till.as_staff(other).sell([("KOHV", 1)], 1000, register="L1R1").status_code == 201
    # the sale made after the deactivation waits for a person: not posted, not lost
    [row] = inbox(shop)
    assert row.status == "quarantined" and row.reason == \
        "authority: staff member was not allowed on this register when the entry was made"
    q = shop["adm"].post(f"/api/v1/sync/quarantine/{row.id}/retry")
    assert q.status_code == 409 and "authority" in q.text
    assert _documents(shop["w"]) == ([], [])


def test_a_sale_made_before_the_deactivation_is_still_accepted_afterwards(till, shop):
    kati = ready(till)
    assert kati.sell([("KOHV", 1)], 1000, register="L1R1").status_code == 201
    till.clock.at += timedelta(minutes=1)
    assert shop["adm"].post(f"/api/v1/admin/staff/{shop['cashier']}/deactivate").status_code == 200
    till.session = shop["w"].till(shop["dev"], shop["manager"], "7351")
    till.contact()
    assert [r.status for r in inbox(shop)] == ["accepted"]


@pytest.mark.parametrize("case", ["signature", "other_key", "body", "no_key"])
def test_unsigned_permissions_make_the_whole_answer_untrusted(till, shop, case):
    kati = ready(till)
    before = till.version()
    with till.f() as s:
        contact = s.scalar(select(EdgeSyncState)).last_contact_at
    assert kati.sell([("KOHV", 1)], 1000, register="L1R1").status_code == 201

    def tamper(data):
        a = data["authority"]
        body = json.loads(a["body"])
        body["version"] += 1
        body["staff"]["intruder"] = {"roles": ["owner"], "till": True}
        forged = authority._canonical(body)
        key = "QUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUE="
        return {**data, "authority": {"signature": {"body": a["body"], "signature": "AAAA"},
                                      "other_key": {"body": forged, "signature": authority._sign(key, forged)},
                                      "body": {"body": forged, "signature": a["signature"]}, "no_key": a}[case]}

    till.tamper = tamper
    if case == "no_key":
        till.agent.central_public_key = None
    assert till.contact()[-1].state == "retry"
    assert till.version() == before and till.outbox()[0].status == "pending"
    with till.f() as s:
        assert s.scalar(select(EdgeSyncState)).last_contact_at == contact           # window not renewed
    # an honest answer afterwards: the resent sale is a duplicate, still one centrally
    till.tamper, till.agent.central_public_key = (lambda d: d), PUBLIC
    till.contact()
    assert till.outbox()[0].status == "acked" and len(_documents(shop["w"])[0]) == 1


def test_an_older_snapshot_never_replaces_a_newer_one_and_an_edited_one_stops_the_till(till, shop):
    kati = ready(till)
    with till.f() as s:
        old = s.scalar(select(PermissionSnapshot))
        old = {"body": old.body, "signature": old.signature}
    shop["w"].staff(shop["adm"], "Mari", [("cashier", shop["loc"])], "5829")
    till.contact()
    new = till.version()
    with till.f() as s:
        authority.store(s, tenant_id="t-a", device_id=till.device, answer=old, public=PUBLIC)
    assert till.version() == new > json.loads(old["body"])["version"]
    with till.f() as s, pytest.raises(authority.UntrustedSnapshot, match="another till"):
        authority.store(s, tenant_id="t-a", device_id="another-device", answer=old, public=PUBLIC)
    with till.f() as s:
        s.execute(text("UPDATE permission_snapshots SET body = replace(body, 'cashier', 'manager')"))
        s.commit()
    r = kati.sell([("KOHV", 1)], 1000, register="L1R1")
    assert r.status_code == 423 and r.json()["error"] == "authority_missing"


def test_a_real_till_without_permissions_cannot_sell(till):
    till.settings.demo_identity = False
    with till.f() as s, pytest.raises(authority.AuthorityMissing):
        authority.guard(s, till.settings, "t-a", staff_id=till.shop["cashier"])


# ------------------------------------------------------------ what the centre issues


def test_snapshot_holds_ids_and_roles_only_and_a_new_version_only_on_change(till, shop):
    ready(till)
    till.contact()
    till.contact()
    [body] = snapshots(shop)
    assert set(body) == {"tenant_id", "device_id", "register_id", "location_id", "staff", "offline_limit_hours",
                         "version", "issued_at"}
    with shop["w"].app.state.session_factory() as s:
        bind_tenant(s, "t-a")
        people = {x.id: x for x in s.scalars(select(Staff).where(Staff.tenant_id == "t-a"))}
    mark = {i: credential(p.pin_hash) for i, p in people.items()}          # changes with the PIN, reveals nothing
    assert body["staff"][shop["cashier"]] == {"roles": ["cashier", "waiter"], "till": True,
                                              "credential": mark[shop["cashier"]]}
    assert body["staff"][shop["manager"]] == {"roles": ["manager"], "till": True, "credential": mark[shop["manager"]]}
    assert "Kati" not in json.dumps(body) and "pin" not in json.dumps(body).lower()
    for p in people.values():
        assert all(x is None or x not in json.dumps(body) for x in (p.pin_hash, p.pin_index))
    # losing the till grant is dated at once; a manager stays as an approver only
    adm = shop["w"].admin()                                     # the first office session has idled out
    r = adm.put(f"/api/v1/admin/staff/{shop['manager']}/registers", {"register_ids": []})
    assert r.status_code == 200
    assert snapshots(shop)[-1]["staff"][shop["manager"]] == {"roles": ["manager"], "till": False,
                                                                "credential": mark[shop["manager"]]}
    assert len(snapshots(shop)) == 2


# ---------------------------------------------------------- a till that lies (by hand)


@pytest.fixture
def forge(shop):
    """push(payload changes, at=…, kind=…) → (status, reason) of the next entry of the shop's device."""
    till, w = shop["till"], shop["w"]
    device = till.get("/api/v1/auth/me").json()["device_id"]
    first = json.loads(_push(till, device)["authority"]["body"])["version"]
    open_drawer(till, shop["reg"])
    state = {"seq": 0, "prev": journal.GENESIS}

    def push(change=None, *, at=None, kind="sale", session=None, base=None):
        payload = {**(base or _sale_payload(shop, "L1R1")), "authority_version": first, **(change or {})}
        item = _wire(device, w.clock, payload, seq=state["seq"] + 1, prev=state["prev"], kind=kind)
        if at is not None:
            e = item["entry"]
            e["at"] = at if isinstance(at, str) else at.isoformat()
            e["hash"] = _digest(e["prev_hash"] + journal._canonical(
                {k: v for k, v in e.items() if k not in ("prev_hash", "hash")}))
        [res] = _push(session or till, device, item)["results"]
        state.update(seq=state["seq"] + 1, prev=item["entry"]["hash"], id=item["entry"]["id"])
        return res["status"], res.get("reason")

    push.first, push.state, push.device = first, state, device
    return push


@pytest.mark.parametrize("change, reason", [
    ({"cashier_id": "nobody"}, "staff member was not allowed on this register"),
    ({"cashier_id": ["x"]}, "staff member was not allowed on this register"),
    ({"cashier_id": "COOK"}, "staff member's role did not allow sale"),
    ({"authority_version": None}, "entry names no permission version"),
    ({"authority_version": True}, "entry names no permission version"),
    ({"authority_version": 2**40}, "entry names no permission version"),
    ({"authority_version": 999}, "permission version 999 was never issued to this device"),
])
def test_forged_sale_claims_are_quarantined(forge, shop, change, reason):
    if change.get("cashier_id") == "COOK":
        change = {"cashier_id": shop["cook"]}
    status, why = forge(change)
    assert status == "quarantined" and why.startswith(f"authority: {reason}")
    assert _documents(shop["w"]) == ([], [])
    assert forge() == ("accepted", None)                        # the stream goes on


def test_another_devices_version_is_refused(forge, shop):
    w = shop["w"]
    other = w.till(w.device(shop["adm"], name="Teine"), shop["cashier"], "4829")
    device = other.get("/api/v1/auth/me").json()["device_id"]
    foreign = json.loads(_push(other, device)["authority"]["body"])["version"]
    status, why = forge({"authority_version": foreign})
    assert status == "quarantined" and "never issued to this device" in why


@pytest.mark.parametrize("change, reason", [
    ({"approved_by": "nobody"}, "refund approver was not a manager or owner here"),
    ({"approved_by": "COOK"}, "refund approver was not a manager or owner here"),
    ({"role": "owner"}, "refund approver was not a manager or owner here"),
    ({"approved_by": None}, "refund approver was not a manager or owner here"),
    ({"approved_by": "SELF"}, "refund was approved by the person who made it"),
    ({"cashier_id": "nobody"}, "staff member was not allowed on this register"),
])
def test_forged_refund_approvals_pay_nothing_out(forge, shop, change, reason):
    assert forge()[0] == "accepted"
    base = {"register_code": "L1R1", "cashier_id": shop["cashier"], "approved_by": shop["manager"], "role": "manager",
            "reason": "test", "original_entry_id": forge.state["id"], "sale_lines": [[1, 1]],
            "expect": {"total_cents": 250}}
    named = {"COOK": shop["cook"], "SELF": shop["cashier"]}
    status, why = forge({k: named.get(v, v) for k, v in change.items()}, kind="refund", base=base)
    assert status == "quarantined" and why.startswith(f"authority: {reason}")
    assert _documents(shop["w"])[1] == []
    assert forge(kind="refund", base=base) == ("accepted", None)
    assert len(_documents(shop["w"])[1]) == 1


def test_manipulated_entry_times_are_refused(forge, shop):
    now = shop["w"].clock
    start = now()
    assert "future" in forge(at=start + timedelta(minutes=6))[1]
    assert "older than its permission version" in forge(at=start - timedelta(minutes=6))[1]
    assert "no valid time" in forge(at="2026-03-10T10:00:00")[1]
    assert "no valid time" in forge(at="eile")[1]
    now.at += timedelta(minutes=10)                             # PIN session stays alive
    assert forge()[0] == "accepted"
    assert "before the previous entry" in forge(at=start)[1]
    assert forge(at=now() - timedelta(minutes=4))[0] == "accepted"      # within the clock tolerance


def test_a_manager_without_a_till_grant_approves_here_but_does_not_sell(forge, shop):
    adm = shop["w"].admin()
    assert adm.put(f"/api/v1/admin/staff/{shop['manager']}/registers", {"register_ids": []}).status_code == 200
    v = {"authority_version": snapshots(shop)[-1]["version"]}
    status, why = forge({**v, "cashier_id": shop["manager"]})
    assert status == "quarantined" and "not allowed on this register" in why
    assert forge(v)[0] == "accepted"
    assert forge(v, kind="refund", base={
        "register_code": "L1R1", "cashier_id": shop["cashier"], "approved_by": shop["manager"], "role": "manager",
        "reason": "test", "original_entry_id": forge.state["id"], "sale_lines": [[1, 1]],
        "expect": {"total_cents": 250}}) == ("accepted", None)


def test_an_old_version_expires_and_never_comes_back(forge, shop):
    w, adm = shop["w"], shop["adm"]
    w.staff(adm, "Mari", [("cashier", shop["loc"])], "5829")
    changed = w.clock()
    new = snapshots(shop)[-1]["version"]
    assert new > forge.first
    w.clock.at += timedelta(hours=80)
    session = w.till(shop["dev"], shop["cashier"], "4829")
    # 72 h after it was replaced no till may still be selling on it
    assert "had expired" in forge(at=changed + timedelta(hours=72, minutes=6), session=session)[1]
    assert forge(at=changed + timedelta(hours=71), session=session)[0] == "accepted"
    assert forge({"authority_version": new}, session=session)[0] == "accepted"
    assert "went back" in forge(session=session)[1]
    assert len(_documents(w)[0]) == 2


def test_version_cannot_go_back_even_before_it_expires(forge, shop):
    shop["w"].staff(shop["adm"], "Mari", [("cashier", shop["loc"])], "5829")
    new = snapshots(shop)[-1]["version"]
    assert forge({"authority_version": new})[0] == "accepted"
    assert "went back" in forge()[1]


# ---------------------------------------------------------------------- PostgreSQL


@PG_ONLY
def test_snapshots_are_tenant_isolated_append_only_and_the_migration_goes_both_ways(forge, shop, database_urls):
    from sqlalchemy.exc import ProgrammingError
    from test_postgres import app_conn

    app = shop["w"].app
    with app_conn(app, "t-a") as c:
        assert c.scalar(text("SELECT count(*) FROM permission_snapshots")) >= 1
    with app_conn(app, "t-b") as c:
        assert c.scalar(text("SELECT count(*) FROM permission_snapshots")) == 0
    for sql in ("UPDATE permission_snapshots SET body = '{}'", "DELETE FROM permission_snapshots"):
        with app_conn(app, "t-a") as c, pytest.raises(ProgrammingError, match="permission denied"):
            c.execute(text(sql))
    assert forge()[0] == "accepted"
    url = database_urls[1]
    version, tables = _migrate(url, "head")
    old, before = _migrate(url, "0046", down=True)
    assert (old, tables - before, before - tables) == ("0046", {"permission_snapshots", "kitchen_line_moves", "kitchen_line_deliveries",
                                                        "stock_levels", "form_answers", "purchase_orders", "purchase_order_lines", "supplier_invoice_notes", "supplier_credits", "supplier_credit_lines", "cost_limits",
                                                        "receiving_sources", "stock_transfer_batches", "stock_transfer_intents", "stock_opening_intents", "stock_opening_decisions", "menu_drafts", "menu_publications", "menu_device_acks", "sale_group_receipt_proofs", "sale_group_proofs",
                                                        "product_stock_settings", "sales_warehouse_settings", "bank_line_decisions",
                                                        "people_pay_terms", "people_work_revisions", "people_day_cost_revisions",
                                                        "people_recurring_costs", "people_result_closes", "people_portal_invites",
                                                        "people_schedule_acks", "people_shared_cost_revisions", "people_shared_cost_weights",
                                                        "people_zero_work_reviews", "people_positions", "people_position_aliases",
                                                        "people_position_links", "people_planning_settings", "people_punch_observations",
                                                        "people_punch_reviews", "people_contract_revisions", "people_contract_acknowledgments",
                                                        "people_access_revisions", "people_access_templates", "people_access_template_revisions", "safe_documents", "safe_form_revisions", "safe_publications", "safe_observations", "safe_deviation_events", "catering_drafts", "catering_draft_revisions", "catering_menu_revisions", "catering_offer_revisions", "catering_offer_marks"}, set())
    assert _migrate(url, "head") == (version, tables)
    [row] = inbox(shop)
    assert row.status == "accepted" and row.entry_at is None    # the entry survives; only the new column was reset


@PG_ONLY
def test_parallel_issuers_never_restore_a_withdrawn_permission(shop):
    """A contact and a deactivation at the same moment: the last version must
    not list the person, whichever transaction came first."""
    from threading import Thread

    w = shop["w"]
    device = shop["till"].get("/api/v1/auth/me").json()["device_id"]
    _push(shop["till"], device)
    f = w.app.state.session_factory
    with f() as s:
        bind_tenant(s, "t-a")
        from axar_pos.models import Staff
        s.get(Staff, shop["cashier"]).active = False
        s.flush()
        authority.refresh(s, "t-a", w.clock())                  # holds the issuer row, not committed
        out = []

        def contact():
            with f() as s2:
                bind_tenant(s2, "t-a")
                s2.get(Staff, shop["cook"]).active = False      # a second change makes this one issue as well
                out.append(authority.for_device(s2, tenant_id="t-a", device_id=device, secret_key=TEST_KEY,
                                                now=w.clock()))
        t = Thread(target=contact)
        t.start()
        t.join(0.5)
        assert t.is_alive()                                     # waits its turn
        s.commit()
        t.join(10)
    body = json.loads(out[0]["body"])
    assert shop["cashier"] not in body["staff"] and shop["cook"] not in body["staff"]
    assert body == snapshots(shop)[-1]


@pytest.mark.skipif(bool(__import__("os").environ.get("AXAR_TEST_PG")), reason="SQLite legacy startup")
def test_existing_sqlite_inbox_upgrades_without_losing_the_original_sale(forge, shop):
    from sqlalchemy import inspect
    from axar_pos.db import migrate

    assert forge()[0] == "accepted"
    [before] = inbox(shop)
    [sale], _ = _documents(shop["w"])
    eng = shop["w"].app.state.admin_engine
    with eng.begin() as c:
        c.exec_driver_sql("ALTER TABLE device_inbox DROP COLUMN entry_at")
        c.exec_driver_sql("DROP TABLE permission_snapshots")
    # Real SQLite 0046-style schema, not a freshly constructed empty database.
    migrate(eng)
    migrate(eng)
    assert "entry_at" in {x["name"] for x in inspect(eng).get_columns("device_inbox")}
    assert "permission_snapshots" in inspect(eng).get_table_names()
    [after] = inbox(shop)
    assert (after.entry_id, after.payload, after.status, after.sale_id) == (
        before.entry_id, before.payload, "accepted", before.sale_id)
    assert after.entry_at is None  # do not invent the historical device timestamp
    assert _documents(shop["w"])[0][0].id == sale.id
    new = json.loads(_push(shop["till"], forge.device)["authority"]["body"])["version"]
    assert forge({"authority_version": new})[0] == "accepted"
    assert len(_documents(shop["w"])[0]) == 2
    assert [row.status for row in inbox(shop)] == ["accepted", "accepted"]
