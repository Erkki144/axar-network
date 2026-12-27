"""#81 O2b, second slice: a till unlocked with a PIN while the centre is away.

Both nodes run with REAL identity: the centre (SQLite or PostgreSQL) and the
till's own node on SQLite with a key of its own. ``net`` is the wire between."""

import base64
import json
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from test_auth import MGR_PW, TEST_KEY, Client, open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_offline_device_binding import _documents

from axar_pos import auth, authority, edge_login
from axar_pos.api import create_app
from axar_pos.config import Settings
from axar_pos.models import (AuthEvent, AuthSession, Device, Location, PermissionSnapshot, Product, Register, Sale,
                             Staff, SyncOutbox, Tenant)
from axar_pos.sync_agent import SyncAgent
from roworder import as_written

TILL_KEY = base64.urlsafe_b64encode(b"t" * 32).decode()      # test-only key of the till's node
KATI, MART, KOKK = "4829", "7351", "9164"


class Edge:
    def __init__(self, shop, tmp_path):
        self.shop, self.w, self.clock = shop, shop["w"], shop["w"].clock
        self.device = shop["till"].get("/api/v1/auth/me").json()["device_id"]
        self.up, self.tamper, self.asked, self.central = True, lambda st, d: (st, d), 0, shop["till"]
        self.settings = Settings(database_url=f"sqlite:///{tmp_path / 'edge.db'}", secret_key=TILL_KEY,
                                 clock=self.clock, edge_device_id=self.device,
                                 central_public_key=authority.public_key(TEST_KEY), central_pin_login=self.net)
        self.app = create_app(self.settings)
        self.f = self.app.state.session_factory
        with self.f.begin() as s:                            # what setting up a till's node will do (#72)
            s.add(Tenant(id="t-a", name="Kassa"))
            s.flush()
            loc = Location(tenant_id="t-a", code="L1", name="L1")
            s.add_all([loc, Product(tenant_id="t-a", sku="KOHV", name="Kohv", price_cents=250)])
            s.flush()
            reg = Register(tenant_id="t-a", location_id=loc.id, code="L1R1", name="Kassa")
            s.add(reg)
            s.flush()
            s.add(Device(id=self.device, tenant_id="t-a", location_id=loc.id, register_id=reg.id, name="Kassa",
                         token_hash=auth.token_hash(shop["dev"]), enrolled_by="setup", created_at=self.clock()))
            self.reg = reg.id
        self.agent = SyncAgent(self.f, "t-a", self.device, self.send, self.clock,
                               central_public_key=self.settings.central_public_key)

    def net(self, pin, device_token):
        self.asked += 1
        if not self.up:
            raise TimeoutError("no answer")
        r = self.w.c.post("/api/v1/auth/pin-login", json={"pin": pin, "with_authority": True},
                          headers={"X-Device-Token": device_token})
        if r.status_code == 200:
            self.central = Client(self.w.c, r.json()["token"], device_token)
        return self.tamper(r.status_code, r.json())

    def send(self, body):
        if not self.up:
            raise ConnectionError("offline")
        r = self.central.post("/api/v1/sync/push", body)
        return r.status_code, r.json()

    def contact(self):
        self.clock.at += timedelta(minutes=6)
        return self.agent.run_until_idle()

    def login(self, pin, token=None, **extra):
        return self.http.post("/api/v1/auth/pin-login", json={"pin": pin, **extra},
                              headers={"X-Device-Token": token or self.shop["dev"]})

    def unlock(self, pin):
        r = self.login(pin)
        assert r.status_code == 200, r.text
        return Client(self.http, r.json()["token"], self.shop["dev"])

    def rows(self, model):
        with self.f() as s:
            return list(s.scalars(select(model).order_by(*as_written(model))))


@pytest.fixture
def edge(shop, tmp_path):
    e = Edge(shop, tmp_path)
    with TestClient(e.app) as c:
        e.http = c
        yield e
    e.app.state.engine.dispose()


def refused(r, status, code):
    assert r.status_code == status
    assert r.json()["error"] == code


def office(edge):
    return edge.w.admin()                  # a fresh office session (the first one idles out)


# ------------------------------------------------------------------ the whole day


def test_unlock_online_then_sell_and_refund_offline_and_everything_arrives_once(edge, shop):
    """First unlock online; then the line is cut: another unlock, a sale and a refund approved by a
    manager's PIN; when it is back, the centre has each document once with the right people."""
    edge.unlock(MART)
    open_drawer(edge.unlock(KATI), edge.reg, 10_000)
    open_drawer(shop["till"], shop["reg"], 10_000)
    edge.up = False
    edge.clock.at += timedelta(hours=5)
    kati = edge.unlock(KATI)
    assert kati.get("/api/v1/auth/me").json()["staff_id"] == shop["cashier"]
    sale = kati.sell(edge.reg, qty=2)
    assert sale.status_code == 201, sale.text
    req = {"sale_id": sale.json()["id"], "register_id": edge.reg, "lines": [{"line_no": 1, "quantity": 1}],
           "reason": "klient tagastas"}
    ok = kati.post("/api/v1/auth/approvals", {"action": "refund", "pin": MART, "request": req})
    assert ok.status_code == 201, ok.text
    done = kati.post(f"/api/v1/sales/{req['sale_id']}/refunds", {k: v for k, v in req.items() if k != "sale_id"},
                     {"Idempotency-Key": str(uuid.uuid4()), "X-Approval-Id": ok.json()["approval_id"]})
    assert done.status_code == 201, done.text
    edge.up = True
    edge.unlock(KATI)
    edge.contact()
    edge.contact()
    assert [(x.entry_type, x.status) for x in edge.rows(SyncOutbox)] == \
        [("drawer_open", "acked"), ("sale", "acked"), ("refund", "acked")]
    [s], [r] = _documents(edge.w)
    assert (s.cashier_id, s.total_cents) == (shop["cashier"], 500)
    assert (r.cashier_id, r.approved_by, r.total_cents) == (shop["cashier"], shop["manager"], 250)


# ------------------------------------------------- what the till keeps and what it does not


def test_the_till_knows_only_people_who_unlocked_it_online_and_no_pin_or_central_hash(edge, shop):
    edge.unlock(KATI)
    [kati] = edge.rows(Staff)
    assert kati.id == shop["cashier"]
    with edge.w.app.state.session_factory() as s:
        centre = {x.id: x for x in s.scalars(select(Staff).where(Staff.tenant_id == "t-a"))}
    [snap] = edge.rows(PermissionSnapshot)
    raw = (edge.settings.database_url.removeprefix("sqlite:///"))
    disk = open(raw, "rb").read()
    for st in centre.values():
        for secret in (st.pin_hash, st.pin_index):
            assert secret is None or secret.encode() not in disk
    assert kati.pin_hash != centre[kati.id].pin_hash and kati.pin_index != centre[kati.id].pin_index
    assert not auth.verify_secret(kati.pin_hash, KATI)                 # only together with the signed mark
    assert json.loads(snap.body)["staff"][kati.id]["credential"] == edge_login.credential(centre[kati.id].pin_hash)
    assert all(KATI not in (x.detail or "") for x in edge.rows(AuthEvent))
    edge.up = False
    refused(edge.login(MART), 401, "pin_not_known_here")               # allowed here, but never unlocked it
    refused(edge.login("8642"), 401, "pin_not_known_here")             # the same answer for a PIN nobody has
    edge.unlock(KATI)


def test_a_plain_browser_login_at_the_centre_gets_no_permission_list(shop):
    r = shop["w"].c.post("/api/v1/auth/pin-login", json={"pin": KATI}, headers={"X-Device-Token": shop["dev"]})
    assert set(r.json()) == {"token", "expires_at", "kind", "idle_minutes", "staff"}


# ----------------------------------------------------------- a change in OFFICE reaches the till


def test_old_pin_stops_at_the_next_contact_and_the_new_one_works_after_one_online_unlock(edge, shop):
    edge.unlock(MART)
    edge.unlock(KATI)
    assert office(edge).put(f"/api/v1/admin/staff/{shop['cashier']}/pin", {"pin": "6058"}).status_code in (200, 204)
    edge.up = False
    edge.unlock(KATI)                          # the till cannot know yet (documented)
    edge.up = True
    edge.unlock(MART)                          # any answer of the centre brings the new permissions
    edge.up = False
    refused(edge.login(KATI), 401, "pin_not_known_here")
    refused(edge.login("6058"), 401, "pin_not_known_here")
    edge.up = True
    edge.unlock("6058")
    edge.up = False
    edge.unlock("6058")


@pytest.mark.parametrize("how", ["a colleague's login", "the background sync"])
def test_deactivation_ends_the_open_session_and_the_offline_pin(edge, shop, how):
    kati = edge.unlock(KATI)
    edge.unlock(MART)
    assert office(edge).post(f"/api/v1/admin/staff/{shop['cashier']}/deactivate").status_code == 200
    if how == "the background sync":
        assert edge.contact()[-1].detail == "heartbeat"
    else:
        edge.unlock(MART)
    assert kati.get("/api/v1/auth/me").status_code == 401
    edge.up = False
    refused(edge.login(KATI), 401, "pin_not_known_here")
    edge.unlock(MART)


def test_losing_the_till_grant_closes_the_till_but_a_manager_still_approves(edge, shop):
    edge.unlock(MART)
    kati = edge.unlock(KATI)
    assert office(edge).put(f"/api/v1/admin/staff/{shop['manager']}/registers", {"register_ids": []}).status_code == 200
    edge.unlock(KATI)
    edge.up = False
    refused(edge.login(MART), 401, "pin_not_known_here")
    req = {"action": "drawer_close", "request": {"drawer_id": 1, "counted_cents": 1}}
    assert kati.post("/api/v1/auth/approvals", {**req, "pin": MART}).status_code == 201
    refused(kati.post("/api/v1/auth/approvals", {**req, "pin": KATI}), 401, "pin_not_known_here")   # not oneself


def test_losing_one_of_two_roles_reaches_the_till(edge, shop):
    kati = edge.unlock(KATI)
    with edge.w.app.state.session_factory.begin() as s:       # OFFICE has no role editor yet
        [waiter] = [r for r in s.get(Staff, shop["cashier"]).roles if r.role == "waiter"]
        s.delete(waiter)
    assert edge.contact()[-1].detail == "heartbeat"
    assert kati.get("/api/v1/auth/me").json()["roles"] == ["cashier"]


def test_a_pin_that_moved_to_another_person_opens_only_the_new_one(edge, shop):
    edge.unlock(KATI)
    adm = office(edge)
    adm.put(f"/api/v1/admin/staff/{shop['cashier']}/pin", {"pin": "6058"})
    assert adm.put(f"/api/v1/admin/staff/{shop['manager']}/pin", {"pin": KATI}).status_code in (200, 204)
    edge.unlock(KATI)
    edge.up = False
    assert edge.unlock(KATI).get("/api/v1/auth/me").json()["staff_id"] == shop["manager"]


# ------------------------------------------------------------------- a definite "no" is final


def test_a_no_from_the_centre_is_never_overruled_by_the_till(edge, shop):
    edge.unlock(KATI)
    refused(edge.login("8642"), 401, "invalid_credentials")
    edge.unlock(KATI)                                                  # somebody else's typo forgets nothing
    edge.tamper = lambda st, d: (429, {"error": "locked"})
    refused(edge.login(KATI), 429, "locked")
    edge.tamper = lambda st, d: (401, {"error": "invalid_credentials"})
    refused(edge.login(KATI), 401, "invalid_credentials")
    edge.up = False
    refused(edge.login(KATI), 429, "locked")                          # central lock also persists
    edge.clock.at += auth.LOCK_MAX + timedelta(seconds=1)
    refused(edge.login(KATI), 401, "pin_not_known_here")               # forgotten with that answer


def test_a_revoked_till_forgets_everyone(edge, shop):
    edge.unlock(MART)
    edge.unlock(KATI)
    assert office(edge).post(f"/api/v1/admin/devices/{edge.device}/revoke").status_code == 200
    refused(edge.login(KATI), 401, "unauthorized")
    edge.up = False
    for pin in (KATI, MART):
        refused(edge.login(pin), 401, "pin_not_known_here")


@pytest.mark.parametrize("answer", [
    (200, None), (200, {}), (200, {"staff": {"id": "x"}}), (502, {"error": "bad_gateway"}), (401, None),
    (401, {"detail": "proxy login"}), (302, {"error": "unauthorized"})])
def test_something_else_answering_is_no_answer(edge, answer):
    edge.unlock(KATI)
    edge.tamper = lambda st, d: answer
    edge.unlock(KATI)                                                  # checked by the till itself
    refused(edge.login(MART), 401, "pin_not_known_here")


def test_a_false_centre_cannot_teach_the_till_a_pin(edge, shop):
    edge.unlock(KATI)

    def forged(st, d):
        body = json.loads(d["authority"]["body"]) | {"version": 999}
        return 200, d | {"staff": {"id": shop["cashier"], "display_name": "Kati"},
                         "authority": {"body": json.dumps(body), "signature": d["authority"]["signature"]}}
    edge.tamper = forged
    refused(edge.login(MART), 401, "pin_not_known_here")
    assert [x.version for x in edge.rows(PermissionSnapshot)] == [authority_version(edge)] and authority_version(edge) < 999
    assert len(edge.rows(Staff)) == 1


def authority_version(edge):
    with edge.f() as s:
        return authority.current_version(s, "t-a", edge.device)


# ----------------------------------------------------------------------- limits of offline


def test_offline_unlock_ends_with_the_offline_limit_and_with_a_clock_set_back(edge):
    edge.unlock(KATI)
    edge.up = False
    start = edge.clock.at
    edge.clock.at = start - timedelta(hours=1)
    refused(edge.login(KATI), 423, "clock_moved_back")
    edge.clock.at = start + timedelta(hours=71)
    edge.unlock(KATI)
    edge.clock.at = start + timedelta(hours=73)
    refused(edge.login(KATI), 423, "offline_limit_exceeded")
    edge.up = True
    edge.unlock(KATI)


def test_guessing_offline_locks_the_till_and_survives_a_restart(edge):
    edge.unlock(KATI)
    edge.up = False
    for i in range(auth.LOCK_AFTER):
        refused(edge.login(f"86{i}2"), 401, "pin_not_known_here")
    refused(edge.login(KATI), 429, "locked")
    again = create_app(edge.settings)
    with TestClient(again) as c:
        r = c.post("/api/v1/auth/pin-login", json={"pin": KATI}, headers={"X-Device-Token": edge.shop["dev"]})
    refused(r, 429, "locked")
    again.state.engine.dispose()
    edge.clock.at += timedelta(minutes=2)
    edge.unlock(KATI)


def test_a_till_that_was_never_online_lets_nobody_in(edge):
    edge.up = False
    refused(edge.login(KATI), 423, "offline_limit_exceeded")
    assert edge.rows(AuthSession) == [] and edge.rows(Sale) == []


def test_edited_permissions_on_the_till_let_nobody_in(edge, shop):
    edge.unlock(KATI)
    edge.up = False
    with edge.app.state.engine.begin() as c:
        assert c.execute(text("UPDATE permission_snapshots SET body = replace(body, '\"cashier\"', '\"owner\"')")).rowcount == 1
    refused(edge.login(KATI), 423, "authority_missing")


def test_roles_come_from_the_centre_and_a_name_or_foreign_token_is_refused(edge, shop):
    edge.unlock(KATI)
    refused(edge.login(KATI, staff_id=shop["cashier"]), 403, "pin_only_mode")
    refused(edge.login(KATI, token="x" * 43), 401, "unauthorized")
    assert edge.unlock(KATI).get("/api/v1/auth/me").json()["roles"] == ["cashier", "waiter"]


# --------------------------------------------------------------------------- setting up


def test_a_till_needs_its_own_key_and_an_encrypted_line(tmp_path):
    base = dict(database_url=f"sqlite:///{tmp_path / 'x.db'}", edge_device_id="d")
    public = authority.public_key(TEST_KEY)
    for bad, why in (({}, "AXAR_POS_SECRET_KEY"), ({"secret_key": TILL_KEY}, "CENTRAL_PUBLIC_KEY"),
                     ({"secret_key": TEST_KEY, "central_public_key": public}, "key of its own")):
        with pytest.raises(RuntimeError, match=why):
            create_app(Settings(**base, **bad))
    for url in ("http://keskus.example", "ftp://keskus.example", "keskus.example", ""):
        with pytest.raises(ValueError, match="https"):
            edge_login.over_http(url)
    edge_login.over_http("https://keskus.example")
    with pytest.raises(OSError):
        edge_login.over_http("http://127.0.0.1:1")(KATI, "token")


def test_online_rejected_guesses_count_toward_offline_device_lock(edge):
    edge.unlock(KATI)
    for i in range(auth.LOCK_AFTER - 1):
        refused(edge.login(f"86{i}2"), 401, "invalid_credentials")
    edge.up = False
    refused(edge.login("8642"), 401, "pin_not_known_here")
    refused(edge.login(KATI), 429, "locked")


def test_central_lock_survives_disconnect_and_restart(edge):
    edge.unlock(KATI)
    for i in range(auth.LOCK_AFTER):
        refused(edge.login(f"86{i}2"), 401, "invalid_credentials")
    refused(edge.login(KATI), 429, "locked")
    edge.up = False
    # The first local backoff would already have expired: central 429 must
    # persist independently until its conservative time limit or a central YES.
    edge.clock.at += auth.LOCK_BASE + timedelta(seconds=1)
    refused(edge.login(KATI), 429, "locked")
    again = create_app(edge.settings)
    with TestClient(again) as c:
        r = c.post("/api/v1/auth/pin-login", json={"pin": KATI},
                   headers={"X-Device-Token": edge.shop["dev"]})
    refused(r, 429, "locked")
    again.state.engine.dispose()
    edge.clock.at += auth.LOCK_MAX + timedelta(seconds=1)
    edge.up = True
    edge.unlock(KATI)
