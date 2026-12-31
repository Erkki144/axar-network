"""Server-side identity (issue #2, RFC-0002 §3 threat model): every row of the
threat table has a negative test here."""

import re
import base64
import json
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from axar_pos import auth
from axar_pos.api import create_app
from axar_pos.config import Settings
from axar_pos.models import (AuthEvent, AuthSession, DiningTable, Location, Product, Refund, Register, Sale,
                             Staff, Tenant)

TEST_KEY = base64.urlsafe_b64encode(b"k" * 32).decode()  # test-only server key
OWNER_PW = "owner-password-123"
MGR_PW = "manager-password-123"


@pytest.fixture
def settings(clock, database_urls) -> Settings:
    app_url, admin_url = database_urls
    return Settings(database_url=app_url, admin_database_url=admin_url, demo_identity=False,
                    secret_key=TEST_KEY, clock=clock)


@pytest.fixture
def world(settings, clock):
    """Tenants A (two locations) and B, each with an owner (password + TOTP)."""
    app = create_app(settings)
    box = auth.SecretBox(TEST_KEY)
    ids = {}
    with app.state.session_factory() as s:
        for tid in ("t-a", "t-b"):
            s.add(Tenant(id=tid, name=f"Firma {tid}"))
        s.flush()
        for tid, code in (("t-a", "L1"), ("t-a", "L2"), ("t-b", "L1")):
            loc = Location(tenant_id=tid, code=code, name=f"{tid} {code}")
            s.add(loc)
            s.flush()
            ids[(tid, code)] = loc.id
            for r in ("R1", "R2"):
                reg = Register(tenant_id=tid, location_id=loc.id, code=f"{code}{r}", name=f"Kassa {code}{r}")
                s.add(reg)
                s.flush()
                ids[(tid, code, r)] = reg.id
            t = DiningTable(tenant_id=tid, location_id=loc.id, code=f"T{code}", name=f"Laud {code}")
            s.add(t)
        s.add_all([Product(tenant_id="t-a", sku="KOHV", name="Kohv", price_cents=250),
                   Product(tenant_id="t-b", sku="TEE", name="Tee", price_cents=200)])
        s.commit()
        secrets_ = {}
        for tid in ("t-a", "t-b"):
            st, secret = auth.bootstrap_owner(s, tenant_id=tid, tenant_name="", owner_name="Omanik",
                                              login="owner", password=OWNER_PW, pin=None, box=box, now=clock())
            secrets_[tid] = secret
    client = TestClient(app)
    client.__enter__()
    w = World(app, client, clock, ids, secrets_)
    yield w
    client.__exit__(None, None, None)
    app.state.engine.dispose()
    app.state.admin_engine.dispose()


class World:
    def __init__(self, app, client, clock, ids, owner_secrets):
        self.app, self.c, self.clock, self.ids, self.owner_secrets = app, client, clock, ids, owner_secrets
        self.step_offset = 0

    def totp(self, secret):
        # Each call uses the next 30-s step so replay protection never trips by accident.
        self.clock.at += timedelta(seconds=31)
        return auth.totp_at(secret, int(self.clock.at.timestamp()) // 30)

    def admin(self, tenant="t-a", login="owner", password=OWNER_PW, secret=None):
        r = self.c.post("/api/v1/auth/login", json={"tenant_id": tenant, "login": login, "password": password,
                                                     "totp": self.totp(secret or self.owner_secrets[tenant])})
        assert r.status_code == 200, r.text
        return Client(self.c, r.json()["token"])

    def staff(self, adm, name, roles, pin, grant=True):
        """Create a person like the office does: roles, PIN and (#81, explicit)
        the tills they may work on: here every active register at their role
        locations. grant=False leaves them without any till."""
        r = adm.post("/api/v1/admin/staff", {"display_name": name, "pin": pin,
                                             "roles": [{"role": ro, "location_id": loc} for ro, loc in roles]})
        assert r.status_code == 201, r.text
        sid = r.json()["id"]
        if grant:
            locs = {loc for _, loc in roles}
            regs = [x["id"] for x in adm.get("/api/v1/admin/registers").json()
                    if None in locs or x["location"]["id"] in locs]
            g = adm.put(f"/api/v1/admin/staff/{sid}/registers", {"register_ids": regs})
            assert g.status_code == 200, g.text
        return sid

    def device(self, adm, tenant="t-a", loc="L1", reg="R1", name="Kassa"):
        body = {"location_id": self.ids[(tenant, loc)], "device_name": name,
                "register_id": self.ids[(tenant, loc, reg)] if reg else None}
        code = adm.post("/api/v1/admin/enrollment-codes", body)
        assert code.status_code == 201, code.text
        r = self.c.post("/api/v1/auth/devices/enroll", json={"code": code.json()["code"]})
        assert r.status_code == 201, r.text
        return r.json()["device_token"]

    def till(self, device_token, staff_id, pin):
        # #81: PIN only; the server finds the person (staff_id is kept for readability).
        r = self.c.post("/api/v1/auth/pin-login", json={"pin": pin}, headers={"X-Device-Token": device_token})
        assert r.status_code == 200, r.text
        return Client(self.c, r.json()["token"], device_token)


class Client:
    def __init__(self, c, token, device=None):
        self.c, self.token, self.device = c, token, device

    @property
    def h(self):
        h = {"Authorization": f"Bearer {self.token}"}
        if self.device:
            h["X-Device-Token"] = self.device
        return h

    def get(self, path):
        return self.c.get(path, headers=self.h)

    def post(self, path, body=None, headers=None):
        return self.c.post(path, json=body, headers={**self.h, **(headers or {})})

    def put(self, path, body=None, headers=None):
        return self.c.put(path, json=body, headers={**self.h, **(headers or {})})

    def sell(self, register_id, qty=1, tendered=1000, key=None):
        pid = next(p["id"] for p in self.get("/api/v1/products").json())
        return self.post("/api/v1/sales/cash", {"register_id": register_id, "tendered_cents": tendered,
                                                "lines": [{"product_id": pid, "quantity": qty}]},
                         {"Idempotency-Key": key or str(uuid.uuid4())})


@pytest.fixture
def shop(world):
    """Tenant A, location L1: owner (back office), cashier, manager, kitchen; one till on R1."""
    adm = world.admin()
    loc = world.ids[("t-a", "L1")]
    cashier = world.staff(adm, "Kati", [("cashier", loc), ("waiter", loc)], "4829")
    manager = world.staff(adm, "Mart", [("manager", loc)], "7351")
    cook = world.staff(adm, "Kokk", [("kitchen", loc)], "9164")
    dev = world.device(adm)
    till = world.till(dev, cashier, "4829")
    return {"w": world, "adm": adm, "cashier": cashier, "manager": manager, "cook": cook, "dev": dev,
            "till": till, "reg": world.ids[("t-a", "L1", "R1")], "loc": loc}


def open_drawer(cl, reg, float_cents=5000):
    r = cl.post("/api/v1/drawer/open", {"register_id": reg, "opening_float_cents": float_cents})
    assert r.status_code == 201, r.text
    return r.json()


# ------------------------------------------------------ startup / headers


def test_demo_identity_and_secret_key_cannot_coexist(tmp_path):
    with pytest.raises(RuntimeError, match="cannot be enabled"):
        create_app(Settings(database_url=f"sqlite:///{tmp_path / 'x.db'}", demo_identity=True, secret_key=TEST_KEY))


def test_forged_identity_headers_grant_nothing(shop):
    c = shop["w"].c
    forged = {"X-Tenant-ID": "t-a", "X-Cashier-ID": "x", "X-Role": "owner"}
    assert c.get("/api/v1/products", headers=forged).status_code == 401
    # A real cashier session plus X-Role: owner is still only a cashier.
    r = shop["till"].c.get("/api/v1/reports/daily", headers={**shop["till"].h, "X-Role": "owner"})
    assert r.status_code == 403


# ---------------------------------------------------- back-office login


def test_password_login_needs_correct_totp_and_rejects_replay(world):
    secret = world.owner_secrets["t-a"]
    code = world.totp(secret)
    body = {"tenant_id": "t-a", "login": "owner", "password": OWNER_PW, "totp": code}
    assert world.c.post("/api/v1/auth/login", json={**body, "totp": "000000" if code != "000000" else "111111"}
                        ).status_code == 401
    assert world.c.post("/api/v1/auth/login", json=body).status_code == 200
    assert world.c.post("/api/v1/auth/login", json=body).status_code == 401      # same code replayed
    assert world.c.post("/api/v1/auth/login", json={**body, "password": "wrong-password-123"}).status_code == 401


def test_password_login_lockout_even_with_correct_credentials(world):
    for _ in range(auth.LOCK_AFTER):
        r = world.c.post("/api/v1/auth/login", json={"tenant_id": "t-a", "login": "owner",
                                                      "password": "nope-nope-nope", "totp": "123456"})
        assert r.status_code == 401
    good = {"tenant_id": "t-a", "login": "owner", "password": OWNER_PW,
            "totp": auth.totp_at(world.owner_secrets["t-a"], int(world.clock.at.timestamp()) // 30)}
    assert world.c.post("/api/v1/auth/login", json=good).status_code == 429
    world.clock.at += timedelta(minutes=5)
    assert world.admin().get("/api/v1/auth/me").json()["mfa"] is True


def test_unknown_login_and_other_tenant_owner_get_same_answer(world):
    for body in ({"tenant_id": "t-a", "login": "ghost"}, {"tenant_id": "t-b", "login": "owner"}):
        r = world.c.post("/api/v1/auth/login", json={**body, "password": OWNER_PW,
                                                      "totp": world.totp(world.owner_secrets["t-a"])})
        assert r.status_code == 401 and r.json()["error"] == "invalid_credentials"


def test_totp_secret_is_encrypted_at_rest(world):
    with world.app.state.session_factory() as s:
        st = s.scalar(select(Staff).where(Staff.tenant_id == "t-a", Staff.login == "owner"))
        assert st.totp_secret_enc.startswith("v1:") and world.owner_secrets["t-a"] not in st.totp_secret_enc
        assert st.password_hash.startswith("$argon2id$")


# ------------------------------------------------------------ devices


def test_enrollment_code_is_single_use_and_expires(world):
    adm = world.admin()
    body = {"location_id": world.ids[("t-a", "L1")], "register_id": world.ids[("t-a", "L1", "R1")],
            "device_name": "Kassa"}
    code = adm.post("/api/v1/admin/enrollment-codes", body).json()["code"]
    assert world.c.post("/api/v1/auth/devices/enroll", json={"code": code}).status_code == 201
    assert world.c.post("/api/v1/auth/devices/enroll", json={"code": code}).status_code == 401
    code2 = adm.post("/api/v1/admin/enrollment-codes", body).json()["code"]
    world.clock.at += auth.ENROLL_TTL + timedelta(seconds=1)
    assert world.c.post("/api/v1/auth/devices/enroll", json={"code": code2}).status_code == 401


def test_enrollment_needs_mfa_back_office_session(shop):
    body = {"location_id": shop["loc"], "register_id": shop["reg"], "device_name": "X"}
    r = shop["till"].post("/api/v1/admin/enrollment-codes", body)
    assert r.status_code == 403 and r.json()["error"] == "wrong_realm"   # #76: a till session never reaches the office


def test_device_token_is_stored_hashed(shop):
    with shop["w"].app.state.session_factory() as s:
        hashes = [d.token_hash for d in s.scalars(select(auth.Device))]
    assert shop["dev"] not in hashes and auth.token_hash(shop["dev"]) in hashes


# ------------------------------------------------------------- PIN login


def test_correct_pin_from_unenrolled_or_foreign_device_is_rejected(shop, world):
    c = world.c
    body = {"pin": "4829"}
    assert c.post("/api/v1/auth/pin-login", json=body).status_code == 401
    assert c.post("/api/v1/auth/pin-login", json=body, headers={"X-Device-Token": "forged"}).status_code == 401
    adm_b = world.admin("t-b")
    dev_b = world.device(adm_b, tenant="t-b")
    assert c.post("/api/v1/auth/pin-login", json=body, headers={"X-Device-Token": dev_b}).status_code == 401


def test_pin_works_only_at_staff_location(shop, world):
    dev_l2 = world.device(shop["adm"], loc="L2")
    r = world.c.post("/api/v1/auth/pin-login", json={"pin": "4829"},
                     headers={"X-Device-Token": dev_l2})
    assert r.status_code == 401
    staff = world.c.get("/api/v1/auth/device", headers={"X-Device-Token": dev_l2}).json()["staff"]
    assert shop["cashier"] not in [x["id"] for x in staff]


def test_pin_brute_force_locks_staff_and_device(shop, world):
    c, dev = world.c, shop["dev"]
    for _ in range(auth.LOCK_AFTER):
        r = c.post("/api/v1/auth/pin-login", json={"pin": "0000"},
                   headers={"X-Device-Token": dev})
        assert r.status_code == 401
    r = c.post("/api/v1/auth/pin-login", json={"pin": "4829"},
               headers={"X-Device-Token": dev})
    assert r.status_code == 429                                   # locked even with the right PIN
    r = c.post("/api/v1/auth/pin-login", json={"pin": "7351"},
               headers={"X-Device-Token": dev})
    assert r.status_code == 429                                   # the device is locked too
    world.clock.at += timedelta(seconds=31)
    assert world.till(dev, shop["cashier"], "4829").get("/api/v1/auth/me").status_code == 200


def test_weak_pins_are_refused(shop):
    for pin in ("1111", "1234", "98765", "12a4", "123"):
        r = shop["adm"].put(f"/api/v1/admin/staff/{shop['cashier']}/pin", {"pin": pin})
        assert r.status_code == 422, pin


# ----------------------------------------------------------- sessions


def test_till_session_is_bound_to_its_device(shop, world):
    till = shop["till"]
    assert till.c.get("/api/v1/products", headers={"Authorization": f"Bearer {till.token}"}).status_code == 401
    other = world.device(shop["adm"], reg="R2")
    r = till.c.get("/api/v1/products", headers={"Authorization": f"Bearer {till.token}", "X-Device-Token": other})
    assert r.status_code == 401


def test_idle_and_absolute_expiry(shop, world, settings):
    till = shop["till"]
    world.clock.at += timedelta(minutes=settings.till_idle_minutes - 1)
    assert till.get("/api/v1/products").status_code == 200      # activity extends idle window
    world.clock.at += timedelta(minutes=settings.till_idle_minutes + 1)
    assert till.get("/api/v1/products").status_code == 401
    fresh = world.till(shop["dev"], shop["cashier"], "4829")
    for _ in range(settings.session_absolute_hours * 6):
        world.clock.at += timedelta(minutes=10)
        if fresh.get("/api/v1/products").status_code != 200:
            break
    assert fresh.get("/api/v1/products").status_code == 401


def test_logout_and_deactivation_and_device_revoke_take_effect_at_once(shop, world):
    till = shop["till"]
    assert till.post("/api/v1/auth/logout").status_code == 204
    assert till.get("/api/v1/products").status_code == 401
    t2 = world.till(shop["dev"], shop["cashier"], "4829")
    assert shop["adm"].post(f"/api/v1/admin/staff/{shop['cashier']}/deactivate").status_code == 200
    assert t2.get("/api/v1/products").status_code == 401
    mgr = world.till(shop["dev"], shop["manager"], "7351")
    dev_id = mgr.get("/api/v1/auth/me").json()["device_id"]
    assert shop["adm"].post(f"/api/v1/admin/devices/{dev_id}/revoke").status_code == 200
    assert mgr.get("/api/v1/products").status_code == 401
    assert world.c.get("/api/v1/auth/device", headers={"X-Device-Token": shop["dev"]}).status_code == 401


def test_session_tokens_are_stored_hashed(shop):
    with shop["w"].app.state.session_factory() as s:
        hashes = set(s.scalars(select(AuthSession.token_hash)))
    assert shop["till"].token not in hashes and auth.token_hash(shop["till"].token) in hashes


# ------------------------------------------------------ roles and scope


def test_no_address_tells_a_cook_what_is_in_the_drawer(shop, world):
    """Owner 29.12: the cash of a till is for those who sell or see sales. Every address that reads is asked as a cook,
    so a new one that carries the drawer is caught here too."""
    did = open_drawer(shop["till"], shop["reg"], 12345)["id"]
    cook = world.till(shop["dev"], shop["cook"], "9164")
    assert cook.get(f"/api/v1/registers/{shop['reg']}/drawer").status_code == 403
    mine = next(r for r in cook.get("/api/v1/registers").json() if r["id"] == shop["reg"])
    assert "open_drawer" not in mine and mine["code"]                       # the till itself is still known
    ids = {"register_id": shop["reg"], "drawer_id": did, "location_id": shop["loc"], "staff_id": shop["cook"]}
    seen = 0
    for route in shop["w"].app.routes:
        if "GET" not in getattr(route, "methods", ()) or not route.path.startswith("/api/") or "stream" in route.path:
            continue
        r = cook.get(re.sub(r"{(\w+)(:\w+)?}", lambda m: str(ids.get(m[1], 1)), route.path))
        seen += r.status_code == 200
        assert not re.search(r"expected_cents|opening_float|cash_sales_cents|12345", r.text), route.path
    assert seen >= 5                                                        # the cook was really let in somewhere
    waiter = world.staff(shop["adm"], "Toomas", [("waiter", shop["loc"])], "2864")
    for who, pin in ((shop["cashier"], "4829"), (waiter, "2864"), (shop["manager"], "7351")):
        till = world.till(shop["dev"], who, pin)
        assert till.get(f"/api/v1/registers/{shop['reg']}/drawer").json()["drawer"]["expected_cents"] == 12345
        assert till.get("/api/v1/registers").json()[0]["open_drawer"]["expected_cents"] == 12345


def test_role_matrix(shop, world):
    kitchen = world.till(shop["dev"], shop["cook"], "9164")
    assert kitchen.sell(shop["reg"]).status_code == 403
    assert kitchen.get("/api/v1/kitchen/tickets").status_code == 200
    assert shop["till"].get("/api/v1/reports/daily").status_code == 403
    assert shop["till"].get("/api/v1/admin/staff").status_code == 403
    assert shop["till"].get("/api/v1/receivables/invoices").status_code == 403     # C3: managers only
    mgr_till = world.till(shop["dev"], shop["manager"], "7351")
    r = mgr_till.get("/api/v1/admin/staff")
    assert r.status_code == 403 and r.json()["error"] == "wrong_realm"   # PIN is not strong auth (#76: office realm)
    assert shop["adm"].get("/api/v1/reports/daily").status_code == 200
    assert shop["adm"].get("/api/v1/receivables/invoices").status_code == 200
    me = shop["till"].get("/api/v1/auth/me").json()
    assert set(me["roles"]) == {"cashier", "waiter"} and "refund.request" in me["permissions"]


def test_money_actions_only_on_the_device_register(shop):
    till, reg = shop["till"], shop["reg"]
    other_reg = shop["w"].ids[("t-a", "L1", "R2")]
    assert till.post("/api/v1/drawer/open", {"register_id": other_reg, "opening_float_cents": 0}).status_code == 403
    open_drawer(till, reg)
    assert till.sell(other_reg).status_code == 403
    assert till.sell(reg).status_code == 201
    assert [r["id"] for r in till.get("/api/v1/registers").json()] == [reg]
    # A back-office session never sells (#76): refused before any handler runs.
    r = shop["adm"].post("/api/v1/sales/cash", {"register_id": reg, "tendered_cents": 1000,
                                                "lines": [{"product_id": 1, "quantity": 1}]},
                         {"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 403 and r.json()["error"] == "wrong_realm"


def test_records_carry_staff_device_and_session(shop):
    open_drawer(shop["till"], shop["reg"])
    sale = shop["till"].sell(shop["reg"]).json()
    me = shop["till"].get("/api/v1/auth/me").json()
    with shop["w"].app.state.session_factory() as s:
        row = s.get(Sale, sale["id"])
        sess = s.scalar(select(AuthSession).where(AuthSession.token_hash == auth.token_hash(shop["till"].token)))
    assert (row.cashier_id, row.device_id, row.session_id) == (shop["cashier"], me["device_id"], sess.id)


def test_tenant_comes_from_the_session_never_the_request(shop, world):
    adm_b = world.admin("t-b")
    cashier_b = world.staff(adm_b, "Bea", [("cashier", None)], "5274")
    till_b = world.till(world.device(adm_b, tenant="t-b"), cashier_b, "5274")
    open_drawer(till_b, world.ids[("t-b", "L1", "R1")])
    sale_b = till_b.sell(world.ids[("t-b", "L1", "R1")]).json()
    for path in (f"/api/v1/sales/{sale_b['id']}", f"/api/v1/sales/{sale_b['id']}/receipt.txt"):
        assert shop["till"].get(path).status_code == 404
    assert {p["sku"] for p in shop["till"].get("/api/v1/products").json()} == {"KOHV"}


def test_location_scope_for_tables(shop, world):
    tables = shop["till"].get("/api/v1/tables").json()
    assert [t["code"] for t in tables] == ["TL1"]
    with world.app.state.session_factory() as s:
        other = s.scalar(select(DiningTable.id).where(DiningTable.code == "TL2"))
    assert shop["till"].post(f"/api/v1/tables/{other}/order").status_code == 404


def test_manager_cannot_grant_owner_or_manage_other_location(shop, world):
    mgr_secret = shop["adm"].put(f"/api/v1/admin/staff/{shop['manager']}/credentials",
                                 {"login": "mart", "password": MGR_PW}).json()["totp_secret"]
    mgr = world.admin(login="mart", password=MGR_PW, secret=mgr_secret)
    loc2 = world.ids[("t-a", "L2")]
    r = mgr.post("/api/v1/admin/staff", {"display_name": "Uus", "pin": "5829",
                                         "roles": [{"role": "owner", "location_id": None}]})
    assert r.status_code == 403
    r = mgr.post("/api/v1/admin/staff", {"display_name": "Uus", "pin": "5829",
                                         "roles": [{"role": "cashier", "location_id": loc2}]})
    assert r.status_code == 403
    r = mgr.post("/api/v1/admin/staff", {"display_name": "Uus", "pin": "5829",   # #60 office "Kõik kohad"
                                         "roles": [{"role": "manager", "location_id": None}]})
    assert r.status_code == 403                                     # a one-place manager cannot make an all-places one
    r = mgr.post("/api/v1/admin/staff", {"display_name": "Uus", "pin": "5829",
                                         "roles": [{"role": "cashier", "location_id": shop["loc"]}]})
    assert r.status_code == 201
    assert mgr.put(f"/api/v1/admin/staff/{shop['cashier']}/credentials",
                   {"login": "kati", "password": MGR_PW}).status_code == 403   # owner only


# --------------------------------------------------------------- step-up


def refund_body(shop, sale, qty=1, reason="klient tagastas"):
    return {"register_id": shop["reg"], "lines": [{"line_no": 1, "quantity": qty}], "reason": reason}


def approve(shop, sale_id, body, approver=None, pin="7351", client=None):
    cl = client or shop["till"]
    return cl.post("/api/v1/auth/approvals", {
        "action": "refund", "approver_id": approver or shop["manager"], "pin": pin,
        "request": {"sale_id": sale_id, **body}})


def refund(shop, sale_id, body, approval=None, key=None, client=None):
    cl = client or shop["till"]
    h = {"Idempotency-Key": key or str(uuid.uuid4())}
    if approval:
        h["X-Approval-Id"] = approval
    return cl.post(f"/api/v1/sales/{sale_id}/refunds", body, h)


@pytest.fixture
def sold(shop):
    open_drawer(shop["till"], shop["reg"])
    return shop["till"].sell(shop["reg"], qty=3).json()


def test_refund_needs_a_different_managers_approval(shop, sold):
    body = refund_body(shop, sold)
    r = refund(shop, sold["id"], body)
    assert r.status_code == 403 and r.json()["error"] == "approval_invalid"
    assert approve(shop, sold["id"], body, approver=shop["cashier"], pin="4829").status_code == 403  # not manager
    a = approve(shop, sold["id"], body)
    assert a.status_code == 201
    r = refund(shop, sold["id"], body, a.json()["approval_id"], key="refund-key-0001")
    assert r.status_code == 201, r.text
    assert (r.json()["approved_by"], r.json()["approver_role"]) == (shop["manager"], "manager")
    assert r.json()["cashier_id"] == shop["cashier"]
    # Idempotent replay works although the approval is used up.
    again = refund(shop, sold["id"], body, a.json()["approval_id"], key="refund-key-0001")
    assert again.status_code == 200 and again.json()["id"] == r.json()["id"]
    # ... but the approval cannot authorise a second refund.
    assert refund(shop, sold["id"], body, a.json()["approval_id"]).status_code == 403


def test_manager_cannot_approve_own_refund(shop, sold, world):
    mgr = world.till(shop["dev"], shop["manager"], "7351")
    body = refund_body(shop, sold)
    r = approve(shop, sold["id"], body, client=mgr)
    assert r.status_code == 403 and r.json()["error"] == "approval_invalid"


def test_approval_is_bound_to_the_exact_request_and_expires(shop, sold, world):
    body = refund_body(shop, sold)
    a = approve(shop, sold["id"], body).json()["approval_id"]
    assert refund(shop, sold["id"], refund_body(shop, sold, qty=2), a).status_code == 403   # other amount
    assert refund(shop, sold["id"], refund_body(shop, sold, reason="muu põhjus"), a).status_code == 403
    world.clock.at += auth.APPROVAL_TTL + timedelta(seconds=1)
    assert refund(shop, sold["id"], body, a).status_code == 403                               # expired
    with world.app.state.session_factory() as s:
        assert s.scalar(select(Refund.id)) is None


def test_approval_cannot_be_used_from_another_session(shop, sold, world):
    body = refund_body(shop, sold)
    a = approve(shop, sold["id"], body).json()["approval_id"]
    other = world.till(shop["dev"], shop["cashier"], "4829")
    assert refund(shop, sold["id"], body, a, client=other).status_code == 403


def test_drawer_variance_needs_approval_for_cashier(shop):
    till = shop["till"]
    d = open_drawer(till, shop["reg"])
    r = till.post(f"/api/v1/drawer/{d['id']}/close", {"counted_cents": 4900})
    assert r.status_code == 403 and r.json()["error"] == "approval_required"
    assert till.get(f"/api/v1/registers/{shop['reg']}/drawer").json()["drawer"]["status"] == "open"
    a = till.post("/api/v1/auth/approvals", {"action": "drawer_close", "approver_id": shop["manager"],
                                              "pin": "7351", "request": {"drawer_id": d["id"], "counted_cents": 4900}})
    assert a.status_code == 201
    r = till.post(f"/api/v1/drawer/{d['id']}/close", {"counted_cents": 4900},
                  {"X-Approval-Id": a.json()["approval_id"]})
    assert r.status_code == 200 and r.json()["variance_cents"] == -100


def test_cash_out_requires_another_managers_bound_one_use_approval(shop):
    till = shop["till"]
    d = open_drawer(till, shop["reg"], 10000)
    body = {"direction": "out", "amount_cents": 3000, "reason_code": "SAFE_DROP",
            "reason_text": "Seifi üleandmine"}
    path = f"/api/v1/drawer/{d['id']}/movements"
    key = str(uuid.uuid4())
    denied = till.post(path, body, {"Idempotency-Key": key})
    assert denied.status_code == 403
    assert denied.json()["error"] == "approval_required"
    bad = till.post("/api/v1/auth/approvals", {
        "action": "drawer_cash_out", "approver_id": shop["cashier"], "pin": "4829",
        "request": {"drawer_id": d["id"], **body}})
    assert bad.status_code == 403

    approved = till.post("/api/v1/auth/approvals", {
        "action": "drawer_cash_out", "approver_id": shop["manager"], "pin": "7351",
        "request": {"drawer_id": d["id"], **body}})
    assert approved.status_code == 201, approved.text
    approval_id = approved.json()["approval_id"]
    # Approval is bound to the exact physical amount and purpose.
    wrong = till.post(path, {**body, "amount_cents": 4000},
                      {"Idempotency-Key": key, "X-Approval-Id": approval_id})
    assert wrong.status_code == 403
    captured = till.post(path, body, {"Idempotency-Key": key, "X-Approval-Id": approval_id})
    assert captured.status_code == 201, captured.text
    assert captured.json()["approval_id"] == approval_id
    replay = till.post(path, body, {"Idempotency-Key": key, "X-Approval-Id": approval_id})
    assert replay.status_code == 201 and replay.json()["id"] == captured.json()["id"]
    # Approval has been consumed; another cash move needs another manager proof.
    again = till.post(path, body, {"Idempotency-Key": str(uuid.uuid4()),
                                   "X-Approval-Id": approval_id})
    assert again.status_code == 403
    current = till.get(f"/api/v1/registers/{shop['reg']}/drawer").json()["drawer"]
    assert current["cash_out_cents"] == 3000
    assert current["expected_cents"] == 7000


def test_cashier_closes_without_approval_when_count_matches(shop):
    d = open_drawer(shop["till"], shop["reg"])
    assert shop["till"].post(f"/api/v1/drawer/{d['id']}/close", {"counted_cents": 5000}).status_code == 200


# ------------------------------------------------------------- audit


def test_auth_events_are_recorded_and_append_only(shop, world):
    world.c.post("/api/v1/auth/pin-login", json={"pin": "0000"},
                 headers={"X-Device-Token": shop["dev"]})
    events = shop["adm"].get("/api/v1/admin/auth-events").json()
    kinds = {(e["event"], e["outcome"]) for e in events}
    assert {("login.pin", "fail"), ("login.pin", "ok"), ("device.enroll", "ok"), ("staff.create", "ok"),
            ("login.password", "ok")} <= kinds
    from axar_pos.models import AppendOnlyViolation

    with world.app.state.session_factory() as s:
        ev = s.scalar(select(AuthEvent))
        ev.outcome = "tampered"
        with pytest.raises(AppendOnlyViolation):
            s.flush()


def test_pin_is_never_returned_or_logged(shop, world):
    staff = shop["adm"].get("/api/v1/admin/staff").json()
    assert all("pin" not in x and "pin_hash" not in x for x in staff)
    with world.app.state.session_factory() as s:
        details = " ".join(e.detail or "" for e in s.scalars(select(AuthEvent)))
    # Random UUIDs (device/session ids) can contain any 4 digits by chance;
    # remove them so a hit really means a logged PIN (was a rare false failure).
    import re

    details = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "<uuid>", details)
    assert "4829" not in details and "7351" not in details


def test_inactive_staff_is_refused_even_if_a_session_was_not_revoked(shop, world):
    """Defence in depth: the per-request check of staff.active, independent of
    session revocation (e.g. a deactivation done directly in the database)."""
    with world.app.state.session_factory() as s:
        s.get(Staff, shop["cashier"]).active = False
        s.commit()
    assert shop["till"].get("/api/v1/products").status_code == 401


def test_rls_hides_other_tenants_staff_on_postgres(shop, world):
    from sqlalchemy import text

    if world.app.state.engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL only")
    with world.app.state.engine.connect() as c:
        c.execute(text("SELECT set_config('app.tenant_id', 't-b', true)"))
        assert {r for (r,) in c.execute(text("SELECT tenant_id FROM staff"))} == {"t-b"}
        assert c.scalar(text("SELECT count(*) FROM staff_roles WHERE tenant_id = 't-a'")) == 0


# ------------------------------------------------- concurrency (AION review #21)


def test_concurrent_wrong_pins_are_all_counted(shop, world):
    """No lost updates: N parallel wrong PINs must count N failures on the
    device (real race on PostgreSQL). #81 PIN-only: a wrong PIN names nobody,
    so the device carries the lockout; no staff member's counter moves."""
    from concurrent.futures import ThreadPoolExecutor

    from axar_pos.models import Device

    n = 12
    world.clock.at = world.clock.at  # frozen clock: all attempts in the same window
    body = {"pin": "0000"}

    def attempt(_):
        return world.c.post("/api/v1/auth/pin-login", json=body, headers={"X-Device-Token": shop["dev"]}).status_code

    with ThreadPoolExecutor(n) as pool:
        codes = list(pool.map(attempt, range(n)))
    assert set(codes) <= {401, 429}
    with world.app.state.session_factory() as s:
        st = s.get(Staff, shop["cashier"])
        dev = s.scalar(select(Device).where(Device.token_hash == auth.token_hash(shop["dev"])))
    failed = codes.count(401)
    assert st.failed_pin_attempts == 0 and dev.failed_pin_attempts == failed, (codes, st.failed_pin_attempts,
                                                                                dev.failed_pin_attempts)
    assert dev.pin_locked_until is not None
    # Parallel guesses cannot all slip past the lockout check: exactly
    # LOCK_AFTER are evaluated, the rest are refused as locked.
    assert failed == auth.LOCK_AFTER and codes.count(429) == n - auth.LOCK_AFTER, codes


def test_concurrent_wrong_passwords_lock_after_the_limit(world):
    from concurrent.futures import ThreadPoolExecutor

    n = 10
    body = {"tenant_id": "t-a", "login": "owner", "password": "wrong-password-xx", "totp": "123456"}
    with ThreadPoolExecutor(n) as pool:
        codes = list(pool.map(lambda _: world.c.post("/api/v1/auth/login", json=body).status_code, range(n)))
    assert codes.count(401) == auth.LOCK_AFTER and codes.count(429) == n - auth.LOCK_AFTER, codes
    with world.app.state.session_factory() as s:
        st = s.scalar(select(Staff).where(Staff.tenant_id == "t-a", Staff.login == "owner"))
    assert st.failed_login_attempts == auth.LOCK_AFTER


@pytest.mark.parametrize("kw,reason", [
    ({"demo_identity": True}, "demo identity"),
    ({"database_url": "sqlite:///x.db"}, "not PostgreSQL"),
    ({"admin_database_url": None}, "same"),
    ({"secret_key": None}, "AXAR_POS_SECRET_KEY"),
])
def test_pilot_profile_refuses_unsafe_configuration(kw, reason):
    good = dict(database_url="postgresql+psycopg://axar_app@db/axar", admin_database_url="postgresql+psycopg://owner@db/axar",
                secret_key=TEST_KEY, profile="pilot")
    assert Settings(**good).pilot_problems() == []
    with pytest.raises(RuntimeError, match=reason):
        create_app(Settings(**{**good, **kw}))


# ------------------------------------------------------ realtime stream scope


def _stream(cl, params="max_s=1&after=0"):
    frames = []
    with cl.c.stream("GET", f"/api/v1/events/stream?{params}", headers=cl.h) as r:
        if r.status_code != 200:
            return r.status_code, []
        cur = {}
        for line in r.iter_lines():
            if not line:
                if cur:
                    frames.append(cur)
                cur = {}
            elif ":" in line and not line.startswith(":"):
                k, v = line.split(":", 1)
                cur[k] = v.strip()
    return 200, frames


def test_open_or_reconnecting_stream_does_not_keep_an_idle_till_unlocked(shop, world, settings):
    """AION review #21 finding 2: the UI reconnects its stream every few
    minutes; that must not count as staff activity, or the till never locks."""
    settings.stream_poll_s = 0.05
    till = shop["till"]
    world.clock.at += timedelta(minutes=settings.till_idle_minutes - 5)
    assert _stream(till)[0] == 200                     # reconnect while the cashier is away
    world.clock.at += timedelta(minutes=6)             # idle since the last REAL request
    assert till.get("/api/v1/products").status_code == 401


def test_stream_of_location_manager_back_office_session_is_location_scoped(shop, world, settings):
    settings.stream_poll_s = 0.05
    loc1, loc2 = shop["loc"], world.ids[("t-a", "L2")]
    secret = shop["adm"].put(f"/api/v1/admin/staff/{shop['manager']}/credentials",
                             {"login": "mart", "password": MGR_PW}).json()["totp_secret"]
    mgr = world.admin(login="mart", password=MGR_PW, secret=secret)   # manager of L1 only
    cash2 = world.staff(shop["adm"], "Liis", [("cashier", loc2)], "6183")
    till2 = world.till(world.device(shop["adm"], loc="L2"), cash2, "6183")
    open_drawer(till2, world.ids[("t-a", "L2", "R1")])                # event at L2
    open_drawer(shop["till"], shop["reg"])                            # event at L1
    _, frames = _stream(mgr)
    locs = {json.loads(f["data"]).get("location_id") for f in frames if f.get("id")}
    assert locs == {loc1}, locs
    _, owner_frames = _stream(shop["adm"])
    assert {json.loads(f["data"]).get("location_id") for f in owner_frames if f.get("id")} == {loc1, loc2}


# ------------------------------------------------------ offline sync (O1b)


def test_sync_push_only_for_the_devices_own_journal_and_quarantine_needs_a_manager(shop):
    me = shop["till"].get("/api/v1/auth/device").json()["device"]
    entry = {"id": "01ARZ3NDEKTSV4RRFFQ69G5FAV", "seq": 1, "stream": "device:x", "type": "sale", "entity": "e",
             "summary": "0" * 64, "at": "2026-03-10T10:00:00+00:00", "prev_hash": "0" * 64, "hash": "0" * 64}
    body = {"device_id": "someone-elses-device", "entries": [{"entry": entry, "payload": "{}",
                                                               "payload_hash": "0" * 64}]}
    r = shop["till"].post("/api/v1/sync/push", body)
    assert r.status_code == 403 and "own journal" in r.json()["message"]
    body["device_id"] = me["id"]
    r = shop["till"].post("/api/v1/sync/push", body)                 # authorised; this entry is invalid
    assert r.status_code == 200 and r.json()["results"][0]["status"] == "chain_broken"
    assert shop["till"].get("/api/v1/sync/quarantine").status_code == 403        # cashier
    assert shop["adm"].get("/api/v1/sync/quarantine").status_code == 200         # owner back office


def test_bank_lines_and_invoices_are_back_office_only(shop):
    """Button audit G3: the statement lines say who paid what - not for a till session."""
    for path in ("/api/v1/receivables/bank-transactions", "/api/v1/receivables/invoices",
                 "/api/v1/receivables/summary", "/api/v1/receivables/invoices?view=open"):
        assert shop["till"].get(path).status_code == 403                  # cashier till
        assert shop["adm"].get(path).status_code == 200                   # owner back office


def test_only_the_back_office_decides_what_a_bank_line_was_for(shop):
    """F106: a cashier's till neither sees the unpaid invoices offered for a line nor closes it."""
    path = "/api/v1/receivables/bank-transactions"
    assert shop["adm"].post("/api/v1/receivables/bank-import", {"lines": [
        {"bank_tx_id": "B-1", "booked_date": "2026-03-10", "amount_cents": 500, "reference": "", "payer": "X"}]}).status_code == 200
    line = shop["adm"].get(path).json()[0]
    ask = lambda who: who.post(f"{path}/{line['id']}/decisions", {"version": 0, "note": "Ei ole arve makse"},      # noqa: E731
                               headers={"Idempotency-Key": "bank-line-decision-1"})
    assert shop["till"].get(f"{path}/{line['id']}/invoices").status_code == 403
    assert ask(shop["till"]).status_code == 403 and shop["adm"].get(path).json()[0]["needs_review"] is True
    assert shop["adm"].get(f"{path}/{line['id']}/invoices").json() == []
    assert ask(shop["adm"]).status_code == 201 and shop["adm"].get(path).json()[0]["needs_review"] is False


def test_losses_report_is_back_office_only(shop):
    """Button audit G9: written-off returns and voids name people and reasons - not for a till session."""
    assert shop["till"].get("/api/v1/admin/losses").status_code == 403                   # cashier till
    assert shop["adm"].get("/api/v1/admin/losses").status_code == 200                    # owner back office


def test_loading_products_from_a_file_needs_the_whole_company(shop, world):
    """Prices and products reach every place: no till session and no manager of one place."""
    secret = shop["adm"].put(f"/api/v1/admin/staff/{shop['manager']}/credentials",
                             {"login": "mart", "password": MGR_PW}).json()["totp_secret"]
    mgr = world.admin(login="mart", password=MGR_PW, secret=secret)                      # manager of L1 only
    body = {"text": "Tootenumber;Nimi;Hind;Käibemaks\nTEE;Tee;1,00;Tavamäär\n"}
    seen = shop["adm"].post("/api/v1/catalog/import/preview", body).json()["hash"]
    for who in (shop["till"], mgr):
        assert who.post("/api/v1/catalog/import/preview", body).status_code == 403
        assert who.post("/api/v1/catalog/import", {**body, "hash": seen}).status_code == 403
        assert who.post("/api/v1/pricing/prices/approve", {"version_ids": ["x"]}).status_code == 403
        for path, sent in (("products/regroup", {"product_ids": [1], "group_id": None}), ("groups/order", {"ids": [1]}),
                           ("old-headings/adopt", {})):
            assert who.post(f"/api/v1/catalog/{path}", sent).status_code == 403, path
    assert shop["till"].get("/api/v1/catalog/export").status_code == 403
    assert shop["adm"].post("/api/v1/catalog/import", {**body, "hash": seen}).status_code == 200
    shop["adm"].post("/api/v1/pricing/lists", {"name": "Sadam"})
    prices = {"text": "Tootenumber;Sadam\nTEE;1,20\n"}
    for who in (shop["till"], mgr):
        assert who.post("/api/v1/pricing/lists/import/preview", prices).status_code == 403
        assert who.post("/api/v1/pricing/lists/import", {**prices, "hash": seen}).status_code == 403
    assert shop["till"].get("/api/v1/pricing/lists/export").status_code == 403
    assert shop["adm"].post("/api/v1/pricing/lists/import/preview", prices).json()["counts"]["change"] == 1
    # the same for goods and recipes: a file reaches every outlet
    for what, text in (("items", "Nimi;Ühik\nSool;kg\n"), ("recipes", "Toode;Koostisosa;Kogus;Ühik\nSai;Sool;1;g\n")):
        for who in (shop["till"], mgr):
            assert who.post(f"/api/v1/inventory/{what}/import/preview", {"text": text}).status_code == 403
            assert who.post(f"/api/v1/inventory/{what}/import", {"text": text, "hash": seen}).status_code == 403
            assert who.get(f"/api/v1/inventory/{what}/export").status_code == 403
        assert shop["adm"].post(f"/api/v1/inventory/{what}/import/preview", {"text": text}).status_code == 200


def test_sales_report_is_back_office_only_and_a_place_manager_sees_only_their_place(shop, world):
    path, l2 = "/api/v1/admin/sales-report", world.ids[("t-a", "L2")]
    assert shop["till"].get(path).status_code == 403                                     # cashier till
    cash2 = world.staff(shop["adm"], "Liis", [("cashier", l2)], "6183")
    till2 = world.till(world.device(shop["adm"], loc="L2"), cash2, "6183")
    for till, reg, qty in ((shop["till"], shop["reg"], 1), (till2, world.ids[("t-a", "L2", "R1")], 2)):
        open_drawer(till, reg)
        assert till.sell(reg, qty=qty).status_code == 201
    secret = shop["adm"].put(f"/api/v1/admin/staff/{shop['manager']}/credentials",
                             {"login": "mart", "password": MGR_PW}).json()["totp_secret"]
    mgr = world.admin(login="mart", password=MGR_PW, secret=secret)                      # manager of L1 only
    everything, own = shop["adm"].get(path).json(), mgr.get(path).json()
    assert {p["location_id"] for p in everything["by_place"]} == {shop["loc"], l2}
    assert {p["location_id"] for p in own["by_place"]} == {shop["loc"]}
    assert own["totals"]["sale_count"] == 1 and everything["totals"]["sale_count"] == 2
    assert mgr.get(f"{path}?location_id={l2}").status_code == 403
    books = "/api/v1/admin/accounting-month?month=2026-03"                               # the month of the whole company
    assert [who.get(books).status_code for who in (shop["adm"], mgr, till2)] == [200, 403, 403]
    assert "Liis" in [p["name"] for p in everything["by_person"]]                        # a name, not an id


def test_the_first_page_is_back_office_only_and_a_place_manager_sees_only_their_place(shop, world):
    url = "/api/v1/admin/today"

    def today(api):
        r = api.get(url)
        assert r.status_code == 200, r.text
        return r.json()

    l2 = world.ids[("t-a", "L2")]
    assert shop["till"].get(url).status_code == 403                                      # cashier till
    cash2 = world.staff(shop["adm"], "Liis", [("cashier", l2)], "6183")
    till2 = world.till(world.device(shop["adm"], loc="L2"), cash2, "6183")
    for till, reg in ((shop["till"], shop["reg"]), (till2, world.ids[("t-a", "L2", "R1")])):
        open_drawer(till, reg)
        assert till.sell(reg).status_code == 201
    product = shop["adm"].get("/api/v1/catalog/products").json()
    pid = (product["products"] if isinstance(product, dict) else product)[0]["id"]
    assert till2.put(f"/api/v1/registers/{world.ids[('t-a', 'L2', 'R1')]}/sold-out",
                     {"product_id": pid, "sold_out": True}).status_code == 200
    secret = shop["adm"].put(f"/api/v1/admin/staff/{shop['manager']}/credentials",
                             {"login": "mart", "password": MGR_PW}).json()["totp_secret"]
    mgr = world.admin(login="mart", password=MGR_PW, secret=secret)                      # manager of L1 only
    everything, own = today(shop["adm"]), today(mgr)
    assert {p["location_id"] for p in everything["places"]} >= {shop["loc"], l2}
    assert everything["totals"]["sale_count"] == 2 and len(everything["sold_out"]) == 1
    assert {p["location_id"] for p in own["places"]} == {shop["loc"]}
    assert own["totals"]["sale_count"] == 1 and own["sold_out"] == []
    # A price waits for the other person, never for the one who set it.
    r = shop["adm"].post("/api/v1/pricing/prices", {"product_id": pid, "price_cents": 990})
    assert r.status_code == 201, r.text
    assert [today(shop["adm"])["waiting"][k] for k in ("prices", "own_prices")] == [0, 1]
    assert [today(mgr)["waiting"][k] for k in ("prices", "own_prices")] == [1, 0]


def test_the_office_search_is_back_office_only_and_names_people_only_to_the_whole_company(shop, world):
    url = "/api/v1/admin/search?q=mart"
    assert shop["till"].get(url).status_code == 403                                      # cashier till
    secret = shop["adm"].put(f"/api/v1/admin/staff/{shop['manager']}/credentials",
                             {"login": "mart", "password": MGR_PW}).json()["totp_secret"]
    mgr = world.admin(login="mart", password=MGR_PW, secret=secret)                      # manager of L1 only
    assert [x["id"] for x in shop["adm"].get(url).json()["people"]] == [shop["manager"]]
    assert mgr.get(url).json()["people"] == []
    assert mgr.get("/api/v1/admin/staff").status_code == 403                             # as the list itself


def test_offline_limit_setting_needs_an_owner_or_tenant_wide_manager(shop, world):
    """POS settings apply to every location: a cashier till and a manager of one
    location may read nothing / change nothing; the owner may (audited)."""
    body = {"offline_limit_hours": 24}
    assert shop["till"].put("/api/v1/admin/pos-settings", body).status_code in (401, 403)
    secret = shop["adm"].put(f"/api/v1/admin/staff/{shop['manager']}/credentials",
                             {"login": "mart", "password": MGR_PW}).json()["totp_secret"]
    mgr = world.admin(login="mart", password=MGR_PW, secret=secret)   # manager of L1 only
    assert mgr.put("/api/v1/admin/pos-settings", body).status_code == 403
    r = shop["adm"].put("/api/v1/admin/pos-settings", body)
    assert r.status_code == 200 and r.json()["offline_limit_hours"] == 24
    assert shop["adm"].get("/api/v1/admin/pos-settings").json()["offline_limit_hours"] == 24


def test_reconciliation_and_trace_need_an_owner_or_tenant_wide_manager(shop, world):
    """#60: the consistency check spans every location of the tenant."""
    assert shop["till"].get("/api/v1/admin/reconciliation").status_code in (401, 403)        # cashier till
    secret = shop["adm"].put(f"/api/v1/admin/staff/{shop['manager']}/credentials",
                             {"login": "mart", "password": MGR_PW}).json()["totp_secret"]
    mgr = world.admin(login="mart", password=MGR_PW, secret=secret)                        # manager of L1 only
    assert mgr.get("/api/v1/admin/reconciliation").status_code == 403
    assert mgr.get("/api/v1/admin/trace/sales/x").status_code == 403
    r = shop["adm"].get("/api/v1/admin/reconciliation")
    assert r.status_code == 200 and r.json()["ok"] is True
    assert shop["adm"].get("/api/v1/admin/trace/sales/x").status_code == 404


def test_catalog_roles_and_four_eyes_with_real_sessions(shop, world):
    """P1-1a with server sessions (demo identity bypasses roles): a cashier
    cannot touch the catalog; a manager scoped to one outlet cannot change
    prices for every outlet; a tenant-wide manager approves what the owner
    proposed, and the owner can never approve the owner's own proposal."""
    adm = shop["adm"]
    assert shop["till"].post("/api/v1/catalog/products",
                             {"sku": "X", "name": "X", "base_price_cents": 100}).status_code == 403
    loc_secret = adm.put(f"/api/v1/admin/staff/{shop['manager']}/credentials",
                         {"login": "mart", "password": MGR_PW}).json()["totp_secret"]
    local_mgr = world.admin(login="mart", password=MGR_PW, secret=loc_secret)
    assert local_mgr.post("/api/v1/catalog/products",
                          {"sku": "X", "name": "X", "base_price_cents": 100}).status_code == 403

    r = adm.post("/api/v1/catalog/products", {"sku": "SELJ", "name": "Seljanka", "base_price_cents": 650})
    assert r.status_code == 201, r.text
    draft = r.json()["price_draft"]
    assert adm.post(f"/api/v1/pricing/prices/{draft['id']}/approve", {}).status_code == 403   # own proposal
    assert local_mgr.post(f"/api/v1/pricing/prices/{draft['id']}/approve", {}).status_code == 403  # outlet scope

    boss = world.staff(adm, "Liis", [("manager", None)], "6618")
    boss_secret = adm.put(f"/api/v1/admin/staff/{boss}/credentials",
                          {"login": "liis", "password": MGR_PW}).json()["totp_secret"]
    tenant_mgr = world.admin(login="liis", password=MGR_PW, secret=boss_secret)
    ok = tenant_mgr.post(f"/api/v1/pricing/prices/{draft['id']}/approve", {})
    assert ok.status_code == 200 and ok.json()["decided_by"] == boss
    assert any(p["sku"] == "SELJ" and p["price_cents"] == 650 for p in shop["till"].get("/api/v1/products").json())


def test_owner_changes_a_staff_pin_old_pin_stops_and_new_pin_works(shop, world):
    """Input path PUT /admin/staff/{id}/pin: the change lands in the staff
    credential (old PIN refused, new PIN accepted on the bound till) and in the
    audit log."""
    adm, dev = shop["adm"], shop["dev"]
    r = adm.put(f"/api/v1/admin/staff/{shop['cashier']}/pin", {"pin": "6157"})
    assert r.status_code == 204, r.text
    old = world.c.post("/api/v1/auth/pin-login", json={"pin": "4829"},
                       headers={"X-Device-Token": dev})
    assert old.status_code == 401
    assert world.till(dev, shop["cashier"], "6157").get("/api/v1/auth/me").status_code == 200
    ev = adm.get("/api/v1/admin/auth-events").json()
    rows = ev if isinstance(ev, list) else ev.get("events", [])
    assert any("pin" in (x.get("event") or "") and x.get("outcome") == "ok" for x in rows), rows[:5]


# ------------------------------------------- shifts in OFFICE (button audit)


def test_office_shift_history_is_location_scoped_and_shows_movements(shop, world):
    """What the till did with cash stays viewable in OFFICE: the drawer list for
    the day and each drawer's cash movements. A location manager sees only
    their location; a till session sees nothing."""
    loc2 = world.ids[("t-a", "L2")]
    reg2 = world.ids[("t-a", "L2", "R1")]
    d1 = open_drawer(shop["till"], shop["reg"])
    did = shop["till"].get(f"/api/v1/registers/{shop['reg']}/drawer").json()["drawer"]["id"]
    r = shop["till"].post(f"/api/v1/drawer/{did}/movements",
                          {"direction": "in", "amount_cents": 1000, "reason_code": "FLOAT_TOPUP",
                           "reason_text": "Vahetusraha"},
                          {"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code in (200, 201), r.text
    cash2 = world.staff(shop["adm"], "Liis", [("cashier", loc2)], "6183")
    open_drawer(world.till(world.device(shop["adm"], loc="L2"), cash2, "6183"), reg2)

    day = world.clock().date().isoformat()
    owner = shop["adm"].get(f"/api/v1/admin/drawers?business_date={day}").json()
    assert {d["register"]["id"] for d in owner["drawers"]} == {shop["reg"], reg2}
    mine = next(d for d in owner["drawers"] if d["id"] == did)
    assert (mine["opened_by_name"], mine["location"]["id"]) == ("Kati", shop["loc"])

    secret = shop["adm"].put(f"/api/v1/admin/staff/{shop['manager']}/credentials",
                             {"login": "mart", "password": MGR_PW}).json()["totp_secret"]
    mgr = world.admin(login="mart", password=MGR_PW, secret=secret)       # manager of L1 only
    assert [d["id"] for d in mgr.get(f"/api/v1/admin/drawers?business_date={day}").json()["drawers"]] == [did]
    other = next(d["id"] for d in owner["drawers"] if d["id"] != did)
    assert mgr.get(f"/api/v1/admin/drawers/{other}").status_code == 403

    detail = mgr.get(f"/api/v1/admin/drawers/{did}").json()
    assert [(m["direction"], m["amount_cents"], m["actor_name"]) for m in detail["movements"]] == [("in", 1000, "Kati")]
    assert shop["till"].get(f"/api/v1/admin/drawers?business_date={day}").status_code in (401, 403)
    assert d1 is not None


def test_office_activity_log_names_people_and_devices_and_filters_problems(shop, world):
    """Button audit G5: the append-only log is readable in OFFICE with names,
    not ids, and can show only the problems. Location managers may not read it."""
    adm = shop["adm"]
    assert adm.post(f"/api/v1/admin/staff/{shop['cook']}/deactivate").status_code == 200
    r = world.c.post("/api/v1/auth/pin-login", json={"pin": "0000"}, headers={"X-Device-Token": shop["dev"]})
    assert r.status_code == 401
    rows = adm.get("/api/v1/admin/auth-events?limit=50").json()
    off = next(x for x in rows if x["event"] == "staff.deactivate")
    assert off["staff_name"] == "Omanik" and off["detail_text"] == "kellele: Kokk"
    pin = next(x for x in rows if x["event"] == "login.pin" and x["outcome"] == "ok")
    assert (pin["staff_name"], pin["device_name"]) == ("Kati", "Kassa")
    problems = adm.get("/api/v1/admin/auth-events?problems_only=true").json()
    assert problems and all(x["outcome"] != "ok" for x in problems)
    assert any(x["event"] == "login.pin" and x["device_name"] == "Kassa" for x in problems)
    secret = adm.put(f"/api/v1/admin/staff/{shop['manager']}/credentials",
                     {"login": "mart", "password": MGR_PW}).json()["totp_secret"]
    mgr = world.admin(login="mart", password=MGR_PW, secret=secret)       # manager of L1 only
    assert mgr.get("/api/v1/admin/auth-events").status_code == 403
    # The office offers the tab only to whom the server will show it (no red 403 screen).
    assert mgr.get("/api/v1/auth/me").json()["audit_log"] is False
    assert adm.get("/api/v1/auth/me").json()["audit_log"] is True


def test_an_unknown_enrolment_code_is_refused_and_audited(world):
    """On PostgreSQL this was a 500 without any trace: the audit row has no company."""
    r = world.c.post("/api/v1/auth/devices/enroll", json={"code": "AAAA-BBBB-CCCC-DDDD"})
    assert (r.status_code, r.json()["error"]) == (401, "invalid_credentials")
    with world.app.state.session_factory() as s:
        [event] = s.scalars(select(AuthEvent).where(AuthEvent.event == "device.enroll"))
        assert (event.tenant_id, event.outcome, event.ip) == (None, "fail", "testclient")
