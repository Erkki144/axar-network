"""F197 (#212): a new PIN also ends what was opened with the old one.

A manager gives a new PIN because the old one is known to somebody else. That somebody may already
stand at an open till: until now that till stayed theirs, for as long as it was used, up to 12 hours."""

import threading
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select
from test_auth import MGR_PW, Client, open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_edge_login import KATI, MART, edge, office  # noqa: F401 - fixtures

from axar_pos import auth
from axar_pos.models import AuthSession, Device, Sale, Staff

NEW = "6058"


def new_pin(adm, staff_id, how="set"):
    url = f"/api/v1/admin/staff/{staff_id}/pin"
    if how == "set":
        r = adm.put(url, {"pin": NEW})
        assert r.status_code == 204, r.text
        return NEW
    r = adm.post(f"{url}/generate")
    assert r.status_code == 200, r.text
    return r.json()["pin"]


def works(client):
    return client.get("/api/v1/auth/me").status_code == 200


def sell(client, body):
    return client.post("/api/v1/sales/cash", body, {"Idempotency-Key": str(uuid.uuid4())})


# ------------------------------------------------------------------------ the centre


@pytest.mark.parametrize("how", ["set", "generate"])
def test_new_pin_ends_every_till_opened_with_the_old_one_at_once(shop, world, how):  # noqa: F811
    adm = world.admin()
    second = world.device(adm, reg="R2", name="Teine kassa")
    here, there = shop["till"], world.till(second, shop["cashier"], KATI)
    colleague = world.till(second, shop["manager"], MART)
    open_drawer(here, shop["reg"])
    sale = {"register_id": shop["reg"], "tendered_cents": 1000,
            "lines": [{"product_id": here.get("/api/v1/products").json()[0]["id"], "quantity": 1}]}
    assert sell(here, sale).status_code == 201

    pin = new_pin(adm, shop["cashier"], how)

    assert sell(here, sale).status_code == 401                          # not one more sale in that name
    assert not works(here) and not works(there)
    assert works(colleague) and works(adm)                              # nobody else is disturbed
    with world.app.state.session_factory() as s:
        assert len(s.scalars(select(Sale).where(Sale.tenant_id == "t-a")).all()) == 1
    again = world.till(shop["dev"], shop["cashier"], pin)               # the person goes on, same drawer
    assert sell(again, sale).status_code == 201


def test_a_refused_pin_changes_nothing(shop, world):  # noqa: F811
    adm = world.admin()
    r = adm.put(f"/api/v1/admin/staff/{shop['cashier']}/pin", {"pin": MART})      # a colleague holds it
    assert r.status_code == 409
    assert works(shop["till"])


def test_a_new_pin_leaves_the_office_login_alone(shop, world):  # noqa: F811
    """The office opens with a password and a code, not with the PIN."""
    owner = world.admin()
    r = owner.put(f"/api/v1/admin/staff/{shop['manager']}/credentials", {"login": "mart2", "password": MGR_PW})
    assert r.status_code == 200, r.text
    mart = world.admin(login="mart2", password=MGR_PW, secret=r.json()["totp_secret"])
    new_pin(mart, shop["manager"])
    assert works(mart)


def test_a_login_with_the_old_pin_at_the_same_moment_does_not_survive(shop, world, settings):  # noqa: F811
    """The old PIN was accepted, its session is not committed yet, and the manager saves the new PIN."""
    f = world.app.state.session_factory
    if f.kw["bind"].dialect.name != "postgresql":
        pytest.skip("SQLite lets one writer in at a time; the overlap needs PostgreSQL")
    pepper, now = auth.pin_pepper(settings.secret_key), world.clock()
    adm, from_db = world.admin(), []
    with f() as s:
        from axar_pos.db import bind_tenant
        bind_tenant(s, "t-a")
        device = s.scalar(select(Device).where(Device.token_hash == auth.token_hash(shop["dev"])))
        person = auth._identify_by_pin(s, device=device, pin=KATI, pepper=pepper, now=now, ip=None)
        sess, _ = auth._new_session(s, staff=person, device=device, kind="till", mfa=False, settings=settings, now=now)
        s.flush()
        sid = sess.id
        t = threading.Thread(target=lambda: from_db.append(new_pin(adm, shop["cashier"])))
        t.start()
        t.join(1.0)
        assert t.is_alive()                                            # it waits for the login's lock
        s.commit()
    t.join(20)
    assert from_db == [NEW]
    with f() as s:
        assert s.scalar(select(AuthSession.revoked_at).where(AuthSession.id == sid)) is not None


# ------------------------------------------------------------- the till's own node


@pytest.mark.parametrize("how", ["a colleague's login", "the background sync"])
def test_the_tills_own_session_ends_at_the_next_contact(edge, shop, how):  # noqa: F811
    kati = edge.unlock(KATI)
    edge.unlock(MART)
    open_drawer(kati, edge.reg, 10_000)
    sale = {"register_id": edge.reg, "tendered_cents": 1000,
            "lines": [{"product_id": kati.get("/api/v1/products").json()[0]["id"], "quantity": 1}]}
    assert sell(kati, sale).status_code == 201
    new_pin(office(edge), shop["cashier"])
    if how == "the background sync":
        edge.contact()
    else:
        mart = edge.unlock(MART)
        assert works(mart)
    assert sell(kati, sale).status_code == 401
    assert len(edge.rows(Sale)) == 1
    assert sell(edge.unlock(NEW), sale).status_code == 201


def test_contacts_without_a_new_pin_end_no_session(edge, shop):  # noqa: F811
    """Another person's new PIN and an ordinary contact are no reason to lock anybody out."""
    edge.unlock(MART)
    kati = edge.unlock(KATI)
    new_pin(office(edge), shop["manager"])
    edge.contact()
    assert works(kati)
    edge.contact()
    assert works(kati)


def test_somebody_who_left_and_came_back_does_not_find_the_old_till_open(edge, shop):  # noqa: F811
    edge.unlock(MART)
    kati = edge.unlock(KATI)
    adm = office(edge)
    assert adm.post(f"/api/v1/admin/staff/{shop['cashier']}/deactivate").status_code == 200
    edge.unlock(MART)                                                  # the till hears that Kati left
    assert not works(kati)
    r = adm.post(f"/api/v1/admin/staff/{shop['cashier']}/return")
    assert r.status_code == 200, r.text
    edge.clock.at += timedelta(seconds=5)
    edge.unlock(MART)                                                  # and that Kati is back, with a new PIN
    assert next(x for x in edge.rows(Staff) if x.id == shop["cashier"]).active
    assert not works(kati)
    assert works(edge.unlock(r.json()["pin"]))
