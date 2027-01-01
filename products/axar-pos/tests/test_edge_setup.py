"""#72 / #81: a till's own node is set up with the one-time code from OFFICE and nothing else.

The centre (SQLite or PostgreSQL) and the node (SQLite) both run with real identity;
the node starts from an empty folder. ``Till.net`` is the wire between them."""

import contextlib
import json
import os
import stat
import threading
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_auth import Client, open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_edge_login import KATI
from test_offline_device_binding import _documents

from conftest import open_shift_without_entry

from axar_pos import auth, authority, edge_setup, edge_sync
from axar_pos.api import create_app
from axar_pos.config import Settings
from axar_pos.models import (AuthEvent, Device, DeviceInbox, EnrollmentCode, Location, PosSettings, PriceList,
                             PriceVersion, Product, ProductBarcode, ProductGroup, Register, Sale, Staff, SyncOutbox,
                             TaxRate, Tenant)
from roworder import as_written

ENROLL = "/api/v1/auth/devices/enroll"


class Till:
    """One node in one folder; ``start`` again = the machine was restarted."""

    def __init__(self, w, folder, local_key=None):
        self.w, self.folder, self.http, self.local_key = w, folder, None, local_key
        self.up, self.tamper, self.after = True, lambda st, d: (st, d), lambda: None
        folder.mkdir()
        self.file = folder / "till.json"
        self.start()

    def start(self):
        self.stop()
        st = edge_setup.load(str(self.file), self.local_key)
        self.settings = Settings(
            local_key=self.local_key,
            database_url=f"sqlite:///{self.folder / 'till.db'}", secret_key=st.secret_key, clock=self.w.clock,
            edge_state=st, central_enroll=lambda code, token: self.net(ENROLL, {"code": code, "device_token": token}),
            central_pin_login=lambda pin, token: self.net("/api/v1/auth/pin-login", {"pin": pin, "with_authority": True},
                                                          token),
            central_sync=self.sync(st.device_token), central_sync_for=self.sync,
            central_catalog=lambda token, have: self.net("/api/v1/sync/catalog", {"have": have}, token),
            central_menu_ack=lambda token, body: self.net("/api/v1/sync/menu-applied", body, token),
            central_group_proof=lambda token, body: self.net("/api/v1/sync/group-proof", body, token))
        self.app = create_app(self.settings)
        self.f = self.app.state.session_factory
        self.http = TestClient(self.app)            # no lifespan: the tests run the sender's rounds themselves

    def stop(self):
        if self.http is not None:
            self.app.state.engine.dispose()

    def sync(self, token):
        return lambda body: self.net("/api/v1/sync/push", body, token)

    def net(self, path, body, token=None):
        if not self.up:
            raise TimeoutError("no answer")
        r = self.w.c.post(path, json=body, headers={"X-Device-Token": token} if token else {})
        self.after()
        return self.tamper(r.status_code, r.json())

    def enroll(self, code):
        return self.http.post(ENROLL, json={"code": code})

    def unlock(self, pin):
        r = self.http.post("/api/v1/auth/pin-login", json={"pin": pin}, headers={"X-Device-Token": self.token})
        assert r.status_code == 200, r.text
        return Client(self.http, r.json()["token"], self.token)

    @property
    def token(self):
        return edge_setup.load(str(self.file), self.local_key).device_token

    def rows(self, model):
        with self.f() as s:
            return list(s.scalars(select(model).order_by(*as_written(model))))


@pytest.fixture
def make_till(shop, tmp_path):
    tills = []

    def make(name="till", **kw):
        tills.append(Till(shop["w"], tmp_path / name, **kw))
        return tills[-1]
    yield make
    for t in tills:
        t.stop()


@pytest.fixture
def till(make_till):
    return make_till()


def code_for(shop, reg="R1", loc="L1"):
    w = shop["w"]
    r = w.admin().post("/api/v1/admin/enrollment-codes", {
        "location_id": w.ids[("t-a", loc)], "device_name": "Kassa ees",
        "register_id": w.ids[("t-a", loc, reg)] if reg else None})
    assert r.status_code == 201, r.text
    return r.json()["code"]


def central(shop, model, *where):
    with shop["w"].app.state.session_factory() as s:
        return list(s.scalars(select(model).where(*where).order_by(*as_written(model))))


def refused(r, status, code):
    assert (r.status_code, r.json()["error"]) == (status, code), r.text
    return r.json()["message"]


def nothing_stored(till):
    assert [till.rows(m) for m in (Tenant, Location, Register, Product, Device)] == [[]] * 5


# ------------------------------------------------------------------ the whole way


def test_a_code_from_office_is_all_a_new_till_needs_to_sell(shop, till):
    """Empty folder -> code -> PIN -> offline sale -> the sale is at the centre once, right to the cent."""
    r = till.enroll(code_for(shop))
    assert r.status_code == 201, r.text
    assert r.json()["device_token"] == till.token
    info = till.http.get("/api/v1/auth/device", headers={"X-Device-Token": till.token}).json()
    assert (info["tenant_name"], info["register_name"], info["register_ready"]) == ("Firma t-a", "Kassa L1R1", True)
    kati = till.unlock(KATI)
    reg = shop["w"].ids[("t-a", "L1", "R1")]
    open_drawer(kati, reg, 10_000)
    till.up = False
    sale = kati.sell(reg)
    assert sale.status_code == 201, sale.text
    till.up = True
    runner = edge_sync.Runner(till.app.state.request_factory, till.settings)
    assert runner.round().state == "idle"
    assert [x.status for x in till.rows(SyncOutbox)] == ["acked", "acked"]
    sales, _ = _documents(shop["w"])
    [got] = [x for x in sales if x.idempotency_key.startswith("edge:")]
    assert (got.cashier_id, got.total_cents, got.vat_cents, got.register_id, got.device_id) == \
        (shop["cashier"], 250, 48, reg, r.json()["device"]["id"])


def test_it_is_still_that_till_after_a_restart_also_without_the_centre(shop, till):
    device = till.enroll(code_for(shop)).json()["device"]["id"]
    open_drawer(till.unlock(KATI), shop["reg"], 10_000)
    till.up = False
    till.start()
    assert till.settings.edge_device_id == device
    assert till.unlock(KATI).sell(shop["reg"]).status_code == 201


def test_the_till_gets_the_centres_prices_limits_and_rules(shop, till):
    w = shop["w"]
    now = w.clock()
    w.app.state.settings.cash_rounding_step_cents = 10
    w.app.state.settings.business_day_cutoff_hour = 5
    with w.app.state.session_factory() as s:
        here, other = PriceList(tenant_id="t-a", name="Siin"), PriceList(tenant_id="t-a", name="Mujal")
        drinks = ProductGroup(tenant_id="t-a", name="Joogid")
        s.add_all([here, other, drinks])
        s.flush()
        # The child has the lower id, so it is sent before its parent.
        child = ProductGroup(tenant_id="t-a", name="Enne")
        s.add(child)
        s.flush()
        drinks.parent_id = child.id
        s.get(Location, w.ids[("t-a", "L1")]).price_list_id = here.id
        kohv = s.scalar(select(Product).where(Product.tenant_id == "t-a", Product.sku == "KOHV"))
        vesi = Product(tenant_id="t-a", sku="VESI", name="Vesi", price_cents=180, group_id=drinks.id)
        s.add(vesi)
        s.flush()
        vesi.prep_station = None
        s.add(ProductBarcode(tenant_id="t-a", product_id=vesi.id, code="4740001"))
        for i, (plist, cents, at, status) in enumerate((
                (None, 300, now - timedelta(days=2), "approved"), (here.id, 320, now - timedelta(days=1), "approved"),
                (here.id, 350, now + timedelta(days=1), "approved"), (here.id, 111, now - timedelta(hours=1), "draft"),
                (other.id, 999, now - timedelta(hours=1), "approved"))):
            s.add(PriceVersion(id=f"v{i}", tenant_id="t-a", product_id=kohv.id, price_list_id=plist, price_cents=cents,
                               valid_from=at, status=status, created_by=shop["manager"], created_at=at,
                               decided_by="x" if status == "approved" else None, decided_at=at))
        s.add(PosSettings(tenant_id="t-a", offline_limit_hours=24, open_price_max_cents=5000, discount_free_pct=7,
                          refund_free_cents=100, refund_free_staff_cents_24h=200, updated_at=now, updated_by="o"))
        s.get(Register, shop["reg"]).receipt_prefix = "K1"
        s.get(Register, shop["reg"]).receipt_floor = 41
        s.commit()
    assert till.enroll(code_for(shop)).status_code == 201
    assert (till.settings.cash_rounding_step_cents, till.settings.business_day_cutoff_hour) == (10, 5)
    assert {p.sku: (p.name, p.prep_station) for p in till.rows(Product)} == \
        {"KOHV": ("Kohv", "kitchen"), "VESI": ("Vesi", None)}
    assert {g.name: g.parent_id for g in till.rows(ProductGroup)} == {"Joogid": child.id, "Enne": None}
    assert sorted((v.id, v.price_cents, v.created_by) for v in till.rows(PriceVersion)) == \
        [("v0", 300, "central"), ("v1", 320, "central"), ("v2", 350, "central")]
    [limits] = till.rows(PosSettings)
    assert (limits.offline_limit_hours, limits.open_price_max_cents, limits.discount_free_pct,
            limits.refund_free_cents, limits.refund_free_staff_cents_24h) == (24, 5000, 7, 100, 200)
    kati = till.unlock(KATI)
    assert {p["sku"]: p["price_cents"] for p in kati.get("/api/v1/products").json()} == {"KOHV": 320, "VESI": 180}
    open_drawer(kati, shop["reg"], 0)
    assert kati.sell(shop["reg"]).status_code == 201
    [sale] = till.rows(Sale)
    assert (sale.total_cents, sale.receipt_label) == (320, "K1-000041")
    till.start()                                    # the rules are kept, not only used once
    assert (till.settings.cash_rounding_step_cents, till.settings.business_day_cutoff_hour) == (10, 5)
    w.clock.at += timedelta(days=1, minutes=1)      # the price of tomorrow starts by itself, without the centre
    with till.f() as s:
        from axar_pos import catalog
        assert catalog.price_for(s, "t-a", s.get(Product, kohv.id), w.ids[("t-a", "L1")], w.clock()) == 350


def test_receipt_numbers_go_on_after_the_last_one_the_centre_knows(shop, till):
    open_drawer(shop["till"], shop["reg"], 0)
    assert [shop["till"].sell(shop["reg"]).status_code for _ in range(2)] == [201, 201]
    till.enroll(code_for(shop))
    kati = till.unlock(KATI)
    open_drawer(kati, shop["reg"], 0)
    kati.sell(shop["reg"])
    assert [s.register_receipt_no for s in till.rows(Sale)] == [3]


def lose_the_database(till):
    till.stop()
    for f in till.folder.glob("till.db*"):
        f.unlink()
    till.start()


def sell_and_send(till, shop, n=1):
    kati = till.unlock(KATI)
    open_shift_without_entry(till.app, 0, "L1R1", shop["cashier"])      # the centre has no shift: its sales wait
    for _ in range(n):
        assert kati.sell(shop["reg"]).status_code == 201
    assert edge_sync.Runner(till.app.state.request_factory, till.settings).round().state == "idle"
    return [s.register_receipt_no for s in till.rows(Sale)]


@pytest.mark.parametrize("after", ["waiting", "dismissed", "accepted"])
def test_a_number_the_centre_only_has_in_the_journal_is_not_given_out_again(shop, till, after):
    """The customer holds receipts 1 and 2; at the centre no sale row carries those numbers."""
    till.enroll(code_for(shop))
    if after == "accepted":                         # 1 waits, 2 is recorded: the centre calls it 1, the customer 2
        kati = till.unlock(KATI)
        open_shift_without_entry(till.app, 0, "L1R1", shop["cashier"])
        kati.sell(shop["reg"])
        edge_sync.Runner(till.app.state.request_factory, till.settings).round()
        open_drawer(shop["till"], shop["reg"], 0)
        kati.sell(shop["reg"])
        edge_sync.Runner(till.app.state.request_factory, till.settings).round()
    else:
        assert sell_and_send(till, shop, 2) == [1, 2]
    inbox = central(shop, DeviceInbox)
    assert [x.status for x in inbox] == (["quarantined", "accepted"] if after == "accepted" else ["quarantined"] * 2)
    if after == "dismissed":
        for x in inbox:
            r = shop["w"].admin().post(f"/api/v1/sync/quarantine/{x.id}/dismiss", {"note": "loetud käsitsi"})
            assert r.status_code == 200, r.text
    lose_the_database(till)
    assert till.enroll(code_for(shop)).status_code == 201
    assert sell_and_send(till, shop) == [3]
    lose_the_database(till)                         # the first device had 2, the second 3: the highest counts
    assert till.enroll(code_for(shop)).status_code == 201
    assert sell_and_send(till, shop) == [4]


def test_only_real_numbers_of_the_same_register_count(shop, till, make_till):
    """A journal is the till's own claim: nonsense in it neither stops a set-up nor moves the series."""
    w = shop["w"]
    till.enroll(code_for(shop))
    assert sell_and_send(till, shop, 2) == [1, 2]
    [first, last] = central(shop, DeviceInbox)
    bad = ['[]', 'not json', '{"expect": 5}', '{"expect": {"register_receipt_no": "900"}}',
           '{"expect": {"register_receipt_no": true}}', '{"expect": {"register_receipt_no": 100000000}}',
           '{"expect": {"register_receipt_no": -4}}', '{"expect": {}}', '[' * 100_000]
    with w.app.state.session_factory.begin() as s:
        for i, payload in enumerate(bad):
            s.add(DeviceInbox(tenant_id="t-a", device_id=last.device_id, seq=last.seq + 1 + i, entry_id=f"bad{i}",
                              entry_type="sale", entry_hash="x", payload=payload, payload_hash="x",
                              status="quarantined", received_at=w.clock()))
    other = make_till("other")
    other.enroll(code_for(shop, reg="R2"))
    assert other.rows(Register)[0].receipt_floor == 1
    lose_the_database(till)
    assert till.enroll(code_for(shop)).status_code == 201
    assert till.rows(Register)[0].receipt_floor == 3
    with w.app.state.session_factory.begin() as s:                    # the highest one is neither first nor last
        for name, n in (("a", 5), ("b", 9), ("c", 6)):
            s.add(Device(id=name, tenant_id="t-a", location_id=w.ids[("t-a", "L1")], register_id=shop["reg"], name=name,
                         token_hash=name, enrolled_by="x", created_at=w.clock()))
            s.add(DeviceInbox(tenant_id="t-a", device_id=name, seq=1, entry_id=f"n-{name}", entry_type="sale",
                              entry_hash="x", payload=json.dumps({"expect": {"register_receipt_no": n}}),
                              payload_hash="x", status="quarantined", received_at=w.clock()))
    lose_the_database(till)
    assert till.enroll(code_for(shop)).status_code == 201
    assert till.rows(Register)[0].receipt_floor == 10


def test_the_vat_rates_are_the_centres(shop, till):
    with shop["w"].app.state.session_factory.begin() as s:
        s.scalar(select(TaxRate).where(TaxRate.category == "reduced")).rate_bp = 1300
    till.enroll(code_for(shop))

    def rates(rows):
        return sorted((r.category, r.rate_bp, r.valid_from, r.valid_to) for r in rows)
    assert rates(till.rows(TaxRate)) == rates(central(shop, TaxRate))


def test_nothing_about_people_costs_or_other_companies_is_sent(shop, till):
    seen = []
    till.tamper = lambda st, d: (seen.append(d), (st, d))[1]
    till.enroll(code_for(shop))
    text = json.dumps(seen)
    [person] = [p for p in central(shop, Staff, Staff.id == shop["cashier"])]
    for secret in (shop["cashier"], shop["manager"], person.pin_hash, person.pin_index):
        assert secret not in text
    for value in (person.display_name, "TEE", "t-b", "L1R2", "L2"):      # quoted: a random token may contain "L2"
        assert f'"{value}"' not in text
    assert '"L1"' in text and '"KOHV"' in text                           # codes do look like this in the answer
    assert till.rows(Staff) == []


# ------------------------------------------------------ interrupted on the way


def test_a_lost_answer_is_repeated_with_the_same_code_and_makes_one_device(shop, till):
    code, before = code_for(shop), len(central(shop, Device))

    def lost():
        raise TimeoutError("the answer never came")
    till.after = lost
    assert "sama koodiga" in refused(till.enroll(code), 503, "centre_unreachable")
    nothing_stored(till)
    assert len(central(shop, Device)) == before + 1            # the centre did it, the till does not know
    till.after = lambda: None
    till.start()                                               # and the machine is restarted in between
    shop["w"].clock.at += timedelta(minutes=20)                # past the code's 15 minutes
    r = till.enroll(code)
    assert r.status_code == 201, r.text
    assert len(central(shop, Device)) == before + 1
    till.unlock(KATI)


def test_a_stop_before_the_database_was_written_can_be_repeated(shop, till, monkeypatch):
    code = code_for(shop)

    def crash(*_a, **_k):
        raise KeyboardInterrupt
    with monkeypatch.context() as m:
        m.setattr(edge_setup, "_store", crash)
        with pytest.raises(KeyboardInterrupt):
            edge_setup.run(till.settings, till.f, code)
    till.start()
    assert till.settings.edge_device_id is None and not list(till.folder.glob("*.lost-*"))
    assert till.enroll(code).status_code == 201


def test_a_stop_after_the_database_was_written_goes_on_by_itself(shop, till):
    device = till.enroll(code_for(shop)).json()["device"]["id"]
    till.settings.edge_state.ready = False                     # as it was just before the last save
    till.settings.edge_state.save()
    till.start()
    assert till.settings.edge_device_id == device
    assert json.loads(till.file.read_text())["ready"] is True


@pytest.mark.parametrize("tamper", [
    lambda d: d["node"].pop("rules"),
    lambda d: d["node"].update(format=2),
    lambda d: d["node"].update(public_key="AAAA"),
    lambda d: d["node"]["register"].update(id=999),
    lambda d: d["node"]["rules"].update(business_timezone="Mars/Olympus"),
    lambda d: d["node"]["rules"].update(cash_rounding_step_cents="5"),
    lambda d: d["node"]["products"][0].update(unheard_of=1),
    lambda d: d["node"]["products"].append(d["node"]["products"][0] | {"id": 77}),            # the same code twice
    lambda d: d["node"]["prices"].append({"id": "v", "product_id": 1}),
], ids=["no-rules", "format", "key", "register", "zone", "rounding", "field", "duplicate", "price"])
def test_an_answer_that_makes_no_sense_changes_nothing(shop, till, tamper):
    code = code_for(shop)

    def change(st, d):
        tamper(d)
        return st, d
    till.tamper = change
    refused(till.enroll(code), 409, "edge_setup_refused")
    nothing_stored(till)
    assert till.settings.edge_device_id is None and till.settings.central_public_key is None
    till.tamper = lambda st, d: (st, d)
    assert till.enroll(code).status_code == 201


@pytest.mark.parametrize("answer", [(200, {"ok": True}), (201, {"hello": "wifi"}), (201, None), (302, {}), (502, {}),
                                    (401, {"error": "portal"})])
def test_a_wifi_login_page_is_not_the_centre(shop, till, answer):
    till.tamper = lambda st, d: answer
    refused(till.enroll(code_for(shop)), 503, "centre_unreachable")
    nothing_stored(till)


# ------------------------------------------------------------ who may do what


def test_a_wrong_used_or_old_code_sets_nothing_up(shop, till, make_till):
    assert "uus kood" in refused(till.enroll("AAAA-BBBB-CCCC-DDDD"), 401, "invalid_credentials")
    used = code_for(shop)
    assert make_till("first").enroll(used).status_code == 201
    refused(till.enroll(used), 401, "invalid_credentials")                 # another till's token: no second device
    old = code_for(shop)
    shop["w"].clock.at += timedelta(minutes=16)
    refused(till.enroll(old), 401, "invalid_credentials")
    nothing_stored(till)


def test_a_code_without_a_register_or_for_a_closed_one_is_not_used_up(shop, till):
    code = code_for(shop, reg=None)
    assert "kassa on valitud" in refused(till.enroll(code), 409, "edge_setup_refused")
    closed = code_for(shop, reg="R2")
    with shop["w"].app.state.session_factory.begin() as s:
        s.get(Register, shop["w"].ids[("t-a", "L1", "R2")]).active = False
    refused(till.enroll(closed), 409, "edge_setup_refused")
    hashes = [auth.token_hash(auth._norm_code(c)) for c in (code, closed)]
    assert [c.used_at for c in central(shop, EnrollmentCode, EnrollmentCode.code_hash.in_(hashes))] == [None, None]


def test_a_browser_that_forgot_the_till_gets_in_again_with_a_new_code(shop, till):
    first = till.enroll(code_for(shop)).json()
    open_drawer(till.unlock(KATI), shop["reg"], 10_000)
    devices, products = len(central(shop, Device)), len(till.rows(Product))
    again = till.enroll(code_for(shop))
    assert again.status_code == 201, again.text
    assert (again.json()["device_token"], again.json()["device"]["id"]) == (first["device_token"], first["device"]["id"])
    assert (len(central(shop, Device)), len(till.rows(Product))) == (devices, products)
    details = [e.detail for e in central(shop, AuthEvent, AuthEvent.event == "device.enroll",
                                         AuthEvent.device_id == first["device"]["id"])]
    assert sorted(details) == ["node=again", "node=new"]
    assert "teise kassa jaoks" in refused(till.enroll(code_for(shop, reg="R2")), 409, "edge_setup_refused")
    assert till.enroll(code_for(shop)).json()["device"]["id"] == first["device"]["id"]     # it stays the till it is
    refused(till.enroll("AAAA-BBBB-CCCC-DDDD"), 401, "invalid_credentials")
    till.up = False
    refused(till.enroll(code_for(shop)), 503, "centre_unreachable")                # nobody gets in without the centre
    assert till.unlock(KATI).sell(shop["reg"]).status_code == 201


def test_a_code_for_another_register_is_named_as_such_and_not_used_up(shop, till, make_till):
    """The answer to the R1 code got lost, then somebody typed a code for R2."""
    def lost():
        raise TimeoutError("the answer never came")
    till.after = lost
    refused(till.enroll(code_for(shop)), 503, "centre_unreachable")
    till.after = lambda: None
    other, devices = code_for(shop, reg="R2"), len(central(shop, Device))
    for _ in range(2):
        said = refused(till.enroll(other), 409, "edge_setup_refused")
        assert "teise kassa jaoks" in said and "vale" not in said
    nothing_stored(till)
    assert len(central(shop, Device)) == devices
    assert make_till("second").enroll(other).status_code == 201                    # the code is still good for its own till
    refused(till.enroll(other), 401, "invalid_credentials")                        # used now: nothing more is told
    old = code_for(shop, reg="R2")
    shop["w"].clock.at += timedelta(minutes=16)
    refused(till.enroll(old), 401, "invalid_credentials")
    assert till.enroll(code_for(shop)).status_code == 201


def test_a_code_of_another_company_says_nothing(shop, till):
    w = shop["w"]
    till.enroll(code_for(shop))
    foreign = "ABCDEFGHJKLMNPQR"
    with w.app.state.session_factory.begin() as s:
        loc = s.scalar(select(Location).where(Location.tenant_id == "t-b"))
        reg = s.scalar(select(Register).where(Register.location_id == loc.id))
        s.add(EnrollmentCode(id="foreign", tenant_id="t-b", code_hash=auth.token_hash(foreign), location_id=loc.id,
                             register_id=reg.id, device_name="x", created_by="x", created_at=w.clock(),
                             expires_at=w.clock() + timedelta(minutes=15)))
    refused(till.enroll(foreign), 401, "invalid_credentials")


def test_a_revoked_till_cannot_come_back_with_a_new_code(shop, till):
    device = till.enroll(code_for(shop)).json()["device"]["id"]
    assert shop["w"].admin().post(f"/api/v1/admin/devices/{device}/revoke").status_code == 200
    for reg in ("R1", "R2"):
        assert "kontoris tühistatud" in refused(till.enroll(code_for(shop, reg=reg)), 409, "edge_setup_refused")


def test_a_node_token_must_be_a_real_token(shop):
    c = shop["w"].c
    for bad in ("", "x" * 42, "x" * 101, "ä" * 43, " " * 43):
        assert c.post(ENROLL, json={"code": code_for(shop), "device_token": bad}).status_code == 422
    r = c.post(ENROLL, json={"code": code_for(shop)})                              # a browser at the centre: as before
    assert r.status_code == 201 and "node" not in r.json()


def test_an_empty_node_opens_nothing_else(shop, till):
    assert till.http.get("/api/v1/setup").json()["needed"] is False                # no company of its own
    r = till.http.post("/api/v1/setup", json={
        "setup_code": "x" * 8, "company_name": "Võõras", "location_name": "Siin", "register_names": ["K"],
        "owner_name": "Mina", "login": "mina", "password": "x" * 20})
    refused(r, 409, "setup_closed")
    assert till.http.get("/api/v1/products").status_code == 401
    assert edge_sync.Runner(till.app.state.request_factory, till.settings).round().state == "not_set_up"
    assert edge_sync.pause_after("not_set_up", 0) == edge_sync.IDLE_S


def test_a_till_set_up_by_hand_is_not_changed_by_a_code(shop, tmp_path):
    from test_edge_login import Edge

    e = Edge(shop, tmp_path)
    refused(TestClient(e.app).post(ENROLL, json={"code": code_for(shop)}), 409, "conflict")
    e.app.state.engine.dispose()


# ------------------------------------------------------- the file and the database


def test_the_file_is_private_and_a_damaged_one_is_never_replaced(shop, till):
    till.enroll(code_for(shop))
    if os.name == "posix":
        assert stat.S_IMODE(till.file.stat().st_mode) == 0o600
    whole = till.file.read_text()
    for damaged in ("", whole[:40], "[]", "{}", json.dumps(json.loads(whole) | {"secret_key": "AAAA"})):
        till.file.write_text(damaged)
        with pytest.raises(RuntimeError, match="damaged"):
            edge_setup.load(str(till.file))
        assert till.file.read_text() == damaged


def test_a_database_with_sales_is_not_taken_over_when_the_file_is_gone(shop, till):
    till.enroll(code_for(shop))
    open_drawer(till.unlock(KATI), shop["reg"], 0)
    kept = till.file.read_text()
    till.file.unlink()
    till.start()
    assert "Ära kustuta andmebaasi" in refused(till.enroll(code_for(shop)), 409, "edge_setup_refused")
    till.file.write_text(kept)
    till.start()
    assert till.unlock(KATI).sell(shop["reg"]).status_code == 201


def test_a_lost_database_starts_over_as_a_new_device_and_syncs(shop, till):
    """The old journal cannot be continued: sale number 1 of a new database under the
    old device would clash with the one the centre has, and stop the sync for good."""
    old = till.enroll(code_for(shop)).json()["device"]["id"]
    open_drawer(shop["till"], shop["reg"], 0)

    def sell():
        kati = till.unlock(KATI)
        open_drawer(kati, shop["reg"], 0)
        assert kati.sell(shop["reg"]).status_code == 201
        assert edge_sync.Runner(till.app.state.request_factory, till.settings).round().state == "idle"
    sell()
    old_token = till.token
    till.stop()
    for f in till.folder.glob("till.db*"):
        f.unlink()
    till.start()
    [kept] = till.folder.glob("till.json.lost-*")
    assert json.loads(kept.read_text())["device_token"] == old_token != till.token
    r = till.enroll(code_for(shop))
    assert r.status_code == 201 and r.json()["device"]["id"] != old
    sell()
    assert sorted((x.device_id == old, x.seq, x.status) for x in central(shop, DeviceInbox)) == \
        [(False, 1, "quarantined"), (False, 2, "accepted"), (True, 1, "accepted"), (True, 2, "accepted")]
    [lost] = central(shop, DeviceInbox, DeviceInbox.status == "quarantined")     # the old shift was never counted
    assert (lost.entry_type, lost.reason.split(":")[0]) == ("drawer_open", "drawer_already_open")


# ----------------------------------------------------------------- start-up settings


def test_from_the_environment(tmp_path, monkeypatch):
    for k in [k for k in os.environ if k.startswith("AXAR_POS_")]:
        monkeypatch.delenv(k)
    path = tmp_path / "till.json"
    monkeypatch.setenv("AXAR_POS_EDGE_STATE", str(path))
    with pytest.raises(ValueError, match="CENTRAL_URL"):
        Settings.from_env()
    monkeypatch.setenv("AXAR_POS_CENTRAL_URL", "http://pos.example.test")
    with pytest.raises(ValueError, match="https"):
        Settings.from_env()
    assert not path.exists()
    monkeypatch.setenv("AXAR_POS_CENTRAL_URL", "https://pos.example.test")
    first, again = Settings.from_env(), Settings.from_env()
    assert first.secret_key == again.secret_key == first.edge_state.secret_key
    assert first.edge_state.device_token == again.edge_state.device_token
    assert all((first.central_enroll, first.central_sync, first.central_pin_login)) and first.edge_device_id is None
    assert authority.public_key(first.secret_key)
    for name in ("SECRET_KEY", "EDGE_DEVICE_ID", "EDGE_DEVICE_TOKEN", "CENTRAL_PUBLIC_KEY", "DEMO_IDENTITY"):
        with monkeypatch.context() as m:
            m.setenv(f"AXAR_POS_{name}", "1")
            with pytest.raises(ValueError, match=name):
                Settings.from_env()


def test_two_taps_set_up_one_till(shop, till, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    code, before = code_for(shop), len(central(shop, Device))
    both, store = threading.Barrier(2), edge_setup._store

    def meet(*a, **k):                              # the first one waits here for the second, which must not come
        with contextlib.suppress(threading.BrokenBarrierError):
            both.wait(2)
        store(*a, **k)
    monkeypatch.setattr(edge_setup, "_store", meet)
    with ThreadPoolExecutor(2) as pool:
        got = list(pool.map(lambda _i: till.enroll(code), range(2)))
    assert [r.status_code for r in got] == [201, 201], [r.text for r in got]
    assert len({r.json()["device"]["id"] for r in got}) == 1
    assert len(central(shop, Device)) == before + 1
    with till.f() as s:
        assert s.scalar(select(func.count()).select_from(Device)) == 1
