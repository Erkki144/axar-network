"""#81: a till that had not heard of a new price sold at the old one. Before: the centre could never record that sale
("Proovi uuesti" gave the same answer for ever), although the money was in the drawer."""

import json
from datetime import timedelta

import pytest
from sqlalchemy import select
from test_auth import MGR_PW, open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_drawer_sync import close, deliver, waiting
from test_edge_catalog import coffee, kati, news, office, publish  # noqa: F401 - fixtures
from test_edge_login import KATI
from test_edge_setup import central, make_till, till  # noqa: F401 - fixtures
from test_receipt_number_kept import at_centre, sell
from test_refund_number_kept import give_back

from axar_pos import closing, offline, reconcile
from axar_pos.models import (AuthEvent, DeviceInbox, DrawerSession, Location, PriceList, PriceVersion, Product, Refund, Register, Sale)

URL = "/api/v1/sync/quarantine"


def later(shop, **kw):
    shop["w"].clock.at += timedelta(**kw)


def r14(shop):
    with shop["w"].app.state.session_factory() as s:
        return reconcile._sale_prices(s, "t-a").out()


def queue(shop):
    return shop["w"].admin().get(URL).json()


def accept(shop, row, when=None):
    return shop["w"].admin().post(f"{URL}/{row['id']}/accept-older-price", {"replaced_at": when or row["older_price"]["replaced_at"]})


def second_product(shop, till, news, cents):
    with office(shop) as s:
        s.add(Product(tenant_id="t-a", sku="TEE", name="Tee", price_cents=0))
    publish(shop, cents, sku="TEE")
    news.round()
    return next(p.id for p in till.rows(Product) if p.sku == "TEE")


def basket(kati, till, *lines, key="basket-0001"):
    r = kati.post("/api/v1/sales/cash", {"register_id": till.rows(Register)[0].id, "tendered_cents": 5_000,
                                         "lines": [{"product_id": p, "quantity": q} for p, q in lines]}, {"Idempotency-Key": key})
    assert r.status_code == 201, r.text
    return r.json()


def test_a_whole_shift_at_the_old_price_is_recorded_in_its_own_shift(shop, till, kati):
    """The till sends the day in one go, its closing included: nobody could press a button in between."""
    later(shop, minutes=1)
    publish(shop, 300)
    later(shop, minutes=1)
    label = sell(kati, till, 2)
    d = till.rows(DrawerSession)[0]
    assert close(kati, d.id, 1_500).status_code == 200
    deliver(till)
    assert waiting(shop) == [] and at_centre(shop) == {label: (500, 1)}
    [c] = central(shop, DrawerSession)
    assert (c.status, c.expected_cents, c.variance_cents, c.note) == ("closed", 1_500, 0, None)
    row = central(shop, DeviceInbox, DeviceInbox.entry_type == "sale")[0]
    assert row.status == "accepted" and row.reason.startswith("older_price: 500 ")
    [log] = central(shop, AuthEvent, AuthEvent.event == "sync.older_price_accepted")
    assert log.outcome == "ok" and log.device_id == row.device_id and row.sale_id in log.detail
    assert r14(shop)["status"] == "ok", r14(shop)


def test_the_sale_keeps_the_customers_price_and_can_be_refunded(shop, till, kati):
    publish(shop, 300)
    later(shop, minutes=1)
    sell(kati, till)
    till.unlock("7351")                                      # the till learns the manager's PIN
    give_back(kati, till, till.rows(Sale)[0].receipt_label, 1)
    deliver(till)
    assert waiting(shop) == []
    assert [x.total_cents for x in central(shop, Refund)] == [250]


def stale_sale(shop, till):
    """The change is two hours old, but a till may be without a line for one hour only."""
    publish(shop, 300)
    later(shop, hours=2)
    with office(shop) as s:
        offline.set_offline_limit(s, tenant_id="t-a", hours=1, actor="x", now=shop["w"].clock())
    return sell(till.unlock(KATI), till)


def test_a_change_older_than_a_till_may_be_alone_is_for_a_manager(shop, till, kati):
    label = stale_sale(shop, till)
    deliver(till)
    [q] = queue(shop)
    old = q["older_price"]
    assert (old["charged_cents"], old["central_cents"]) == (250, 300)
    assert [(x["name"], x["quantity"], x["charged_unit_cents"], x["central_unit_cents"]) for x in old["lines"]] == [("Kohv", 1, 250, 300)]
    assert shop["w"].admin().post(f"{URL}/{q['id']}/retry").status_code == 409
    r = accept(shop, q)
    assert r.status_code == 200 and r.json()["status"] == "resolved", r.text
    assert at_centre(shop) == {label: (250, 1)} and queue(shop) == []
    [log] = central(shop, AuthEvent, AuthEvent.event == "sync.older_price_accepted")
    assert log.staff_id == central(shop, DeviceInbox, DeviceInbox.status == "resolved")[0].resolved_by
    assert accept(shop, q).status_code == 409 and len(central(shop, Sale)) == 1      # once
    assert r14(shop)["status"] == "ok"


def test_each_product_is_recorded_at_the_price_the_customer_paid(shop, till, kati, news):
    tee = second_product(shop, till, news, 180)
    kohv = next(p.id for p in till.rows(Product) if p.sku == "KOHV")
    later(shop, minutes=1)
    publish(shop, 200, sku="TEE")
    later(shop, minutes=1)
    publish(shop, 300)
    later(shop, minutes=1)
    publish(shop, 320)
    later(shop, minutes=1)
    basket(kati, till, (kohv, 1), (tee, 2))
    deliver(till)
    [sale] = central(shop, Sale)
    with shop["w"].app.state.session_factory() as s:
        assert [(x.sku, x.unit_price_cents) for x in s.get(Sale, sale.id).lines] == [("KOHV", 250), ("TEE", 180)]
    assert waiting(shop) == [] and r14(shop)["status"] == "ok"


def test_two_possible_answers_are_no_proof(shop, till, kati, news):
    """2,50 + 1,80 and 2,60 + 1,70 are both 4,30: nobody can say which price the customer paid."""
    tee = second_product(shop, till, news, 180)
    kohv = next(p.id for p in till.rows(Product) if p.sku == "KOHV")
    later(shop, minutes=1)
    now = shop["w"].clock()
    with office(shop) as s:                                       # both change in one moment
        for sku, cents in (("KOHV", 260), ("TEE", 170)):
            p = s.scalar(select(Product).where(Product.tenant_id == "t-a", Product.sku == sku))
            s.add(PriceVersion(id=f"v-{sku}", tenant_id="t-a", product_id=p.id, price_cents=cents, valid_from=now, status="approved",
                               created_by="a", created_at=now, decided_by="b", decided_at=now))
        s.add(PriceVersion(id="v-old", tenant_id="t-a", product_id=coffee(s).id, price_cents=250, valid_from=now - timedelta(days=9),
                           status="approved", created_by="a", created_at=now - timedelta(days=9), decided_by="b",
                           decided_at=now - timedelta(days=9)))
    later(shop, minutes=1)
    publish(shop, 300)
    later(shop, minutes=1)
    basket(kati, till, (kohv, 1), (tee, 1))
    deliver(till)
    [q] = queue(shop)
    assert q["reason"].startswith("price_mismatch: till charged 430") and q["older_price"] is None
    assert accept(shop, q, now.isoformat()).status_code == 409 and central(shop, Sale) == []


def cheat(shop, change, status="quarantined"):          # only the sale; the drawer's entry stays
    """Change the received entry, as a tampered till could have sent it."""
    with office(shop) as s:
        row = s.scalar(select(DeviceInbox).where(DeviceInbox.status == status, DeviceInbox.entry_type == "sale"))
        p = json.loads(row.payload)
        change(p)
        row.payload = json.dumps(p)


@pytest.fixture
def old_sale(shop, till, kati):
    """One sale waiting for a manager: the change is older than the limit."""
    stale_sale(shop, till)
    deliver(till)
    return queue(shop)[0]


@pytest.mark.parametrize("change", [
    lambda p: p["expect"].update(total_cents=249, cash_due_cents=249),          # a price that was never approved
    lambda p: p["expect"].update(total_cents=250.0),
    lambda p: p.update(expect=None),
    lambda p: p.update(lines=[["KOHV", 1.0]]),
    lambda p: p.update(lines=[["NONE", 1]]),
    lambda p: p.update(lines=[[["KOHV"], 1]]),
    lambda p: p.update(lines=[]),
    lambda p: p.update(kind="bill"),
    lambda p: p.update(register_code=["R1"]),
    lambda p: p.update(register_code="R9"),
], ids=["never-approved", "float-total", "no-expect", "float", "unknown", "nested", "empty", "bill", "list-code", "no-register"])
def test_only_an_exact_total_of_approved_prices_is_a_proof(shop, old_sale, change):
    cheat(shop, change)
    [q] = queue(shop)
    assert q["older_price"] is None
    assert accept(shop, q, old_sale["older_price"]["replaced_at"]).status_code == 409 and central(shop, Sale) == []


def test_the_manager_confirms_what_was_shown(shop, old_sale):
    assert accept(shop, old_sale, "2020-01-01T00:00:00+00:00").status_code == 409
    assert accept(shop, old_sale, "2020-01-01T00:00:00").status_code == 422      # no time zone
    assert accept(shop, old_sale).status_code == 200


def test_only_a_manager_of_the_place_accepts(shop, world, old_sale):
    url, body = f"{URL}/{old_sale['id']}/accept-older-price", {"replaced_at": old_sale["older_price"]["replaced_at"]}
    assert shop["till"].post(url, body).status_code in (401, 403)
    adm = world.admin()
    other = world.staff(adm, "Liis", [("manager", world.ids[("t-a", "L2")])], "9462")
    secret = adm.put(f"/api/v1/admin/staff/{other}/credentials", {"login": "liis", "password": MGR_PW}).json()["totp_secret"]
    assert world.admin(login="liis", password=MGR_PW, secret=secret).post(url, body).status_code == 404
    assert central(shop, Sale) == []


def test_a_closed_day_is_not_opened_by_it(shop, old_sale, monkeypatch):
    monkeypatch.setattr(closing, "is_closed", lambda *a: True)
    r = accept(shop, old_sale)
    assert r.status_code == 409 and "day_closed" in r.text and central(shop, Sale) == []


def test_a_price_of_this_place_counts_and_another_places_does_not(shop, till, kati, news):
    w = shop["w"]
    with office(shop) as s:
        here, there = PriceList(tenant_id="t-a", name="Siin"), PriceList(tenant_id="t-a", name="Mujal")
        s.add_all([here, there])
        s.flush()
        s.get(Location, w.ids[("t-a", "L1")]).price_list_id = here.id
        ids = here.id, there.id
    publish(shop, 220, price_list=ids[0])
    publish(shop, 190, price_list=ids[1])
    news.round()
    later(shop, minutes=1)
    publish(shop, 240, price_list=ids[0])
    later(shop, minutes=1)
    label = sell(kati, till)
    deliver(till)
    assert at_centre(shop) == {label: (220, 1)} and r14(shop)["status"] == "ok"


def test_the_nightly_check_still_finds_a_wrong_price(shop, till, kati):
    publish(shop, 300)
    later(shop, minutes=1)
    sell(kati, till)
    deliver(till)
    assert r14(shop)["status"] == "ok"
    with shop["w"].app.state.admin_engine.begin() as con:                                  # a line changed behind the application
        con.exec_driver_sql("UPDATE sale_lines SET unit_price_cents = 240")
    assert r14(shop)["status"] != "ok"
    with shop["w"].app.state.admin_engine.begin() as con:
        con.exec_driver_sql("UPDATE sale_lines SET unit_price_cents = 250")
    assert r14(shop)["status"] == "ok"
    cheat(shop, lambda p: p["expect"].update(total_cents=251), status="accepted")    # the proof is gone
    assert r14(shop)["status"] != "ok"
