"""A combo sold on a till without the centre is recorded there cent for cent, or waits and says why (K6).
Kohv 2,50 and Saiake 1,99 together 4,00: 0,27 and 0,22 off each."""

import json
from datetime import timedelta

import pytest
from sqlalchemy import select
from test_auth import open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_drawer_sync import deliver, waiting
from test_edge_catalog import news, office, publish  # noqa: F401 - fixture
from test_edge_login import KATI
from test_edge_setup import central, code_for, make_till, till  # noqa: F401 - fixtures
from test_till_bill_discounts import nothing_recorded, rewrite
from test_till_bills import failed_checks, reg, tender

from axar_pos import combos
from axar_pos.models import Combo, ComboVersion, OrderLine, Product, Sale, SaleLine


@pytest.fixture(autouse=True)
def sai(world):  # noqa: F811
    with world.app.state.session_factory.begin() as s:
        s.add(Product(tenant_id="t-a", sku="SAI", name="Saiake", price_cents=199))


def set_up(shop, cents=400, combo=None, location=None, name="Hommik"):
    with office(shop) as s:
        now = shop["w"].clock()
        ids = [s.scalar(select(Product.id).where(Product.tenant_id == "t-a", Product.sku == x)) for x in ("KOHV", "SAI")]
        v = combos.propose(s, "t-a", actor="a", now=now, name=name, price_cents=cents, parts=[{"products": [i]} for i in ids],
                           combo_id=combo, location_id=location)
        combos.decide(s, "t-a", v.id, actor="b", now=now, approve=True)
        return v.combo_id


@pytest.fixture
def kati(shop, till):  # noqa: F811
    set_up(shop)
    assert till.enroll(code_for(shop)).status_code == 201
    k = till.unlock(KATI)
    open_drawer(k, reg(till), 1_000)
    return k


def offered(kati, till):
    return [(x["id"], x["name"], x["price_cents"], x["offered"]) for x in kati.get(f"/api/v1/combos?register_id={reg(till)}").json()]


def ring(kati, till, combo, qty=1):
    o = kati.post(f"/api/v1/registers/{reg(till)}/express-order", {}).json()
    goods = {p.sku: p.id for p in till.rows(Product)}
    r = kati.put(f"/api/v1/orders/{o['id']}/lines", {"version": o["version"], "lines": [
        {"product_id": goods[x], "quantity": qty, "combo": {"id": combo, "no": 1}} for x in ("KOHV", "SAI")]})
    assert r.status_code == 200, r.text
    return o["id"]


@pytest.mark.parametrize("kind", ["bill", "cash"])
def test_a_combo_made_without_the_centre_is_recorded_there(shop, till, kati, kind):  # noqa: F811
    [(combo, *_)] = offered(kati, till)
    till.up = False
    if kind == "bill":
        tender(kati, till, ring(kati, till, combo, 3), "cash", 1200, 1200, tendered_cents=2_000)
    else:
        goods = {p.sku: p.id for p in till.rows(Product)}
        r = kati.post("/api/v1/sales/cash", {"register_id": reg(till), "tendered_cents": 1200, "lines": [
            {"product_id": goods[x], "quantity": 3, "combo": {"id": combo, "no": 1}} for x in ("KOHV", "SAI")]},
            {"Idempotency-Key": "till-combo-1"})
        assert r.status_code == 201, r.text
    till.up = True
    deliver(till)
    assert waiting(shop) == []
    [s] = central(shop, Sale)
    assert s.total_cents == 1200
    assert [(x.combo_name, x.combo_off_cents, x.gross_cents) for x in central(shop, SaleLine)] == [("Hommik", 27, 669), ("Hommik", 22, 531)]
    if kind == "bill":
        assert [(x.combo_no, x.combo_off_cents) for x in central(shop, OrderLine)] == [(1, 27), (1, 22)]
    assert failed_checks(shop) == []


def test_a_changed_combo_reaches_the_till_and_the_old_words_still_count(shop, till, kati, news):  # noqa: F811
    [(combo, *_)] = offered(kati, till)
    shop["w"].clock.at += timedelta(minutes=1)
    set_up(shop, 350, combo)
    shop["w"].clock.at += timedelta(minutes=1)
    tender(kati, till, ring(kati, till, combo), "card", 400, 400)                          # it has not heard of it
    assert news.round() > 0
    assert offered(kati, till) == [(combo, "Hommik", 350, True)]
    assert news.round() == 0
    tender(kati, till, ring(kati, till, combo), "card", 350, 350)
    with office(shop) as s:
        combos.set_active(s, "t-a", combo, False, now=shop["w"].clock())
    assert news.round() > 0 and offered(kati, till) == []
    deliver(till)
    assert waiting(shop) == [] and sorted(s.total_cents for s in central(shop, Sale)) == [350, 400] and failed_checks(shop) == []


def test_a_combo_of_another_place_does_not_come_to_the_till(shop, till, kati, news):  # noqa: F811
    set_up(shop, 300, location=shop["w"].ids[("t-a", "L2")], name="Mujal")
    news.round()
    assert [x[1] for x in offered(kati, till)] == ["Hommik"] and len(till.rows(Combo)) == 1


def test_a_combo_at_the_price_a_part_had_before(shop, till, kati):  # noqa: F811
    [(combo, *_)] = offered(kati, till)
    shop["w"].clock.at += timedelta(minutes=1)
    publish(shop, 300)
    shop["w"].clock.at += timedelta(minutes=1)
    tender(kati, till, ring(kati, till, combo), "card", 400, 400)                          # the same total, other cents on the lines
    deliver(till)
    assert waiting(shop) == [] and failed_checks(shop) == []
    assert [(x.unit_price_cents, x.combo_off_cents) for x in central(shop, SaleLine)] == [(250, 27), (199, 22)]


def test_a_combo_replaced_too_long_ago_waits(shop, till, kati):  # noqa: F811
    [(combo, *_)] = offered(kati, till)
    set_up(shop, 350, combo)
    order = ring(kati, till, combo)
    with office(shop) as s:                                          # replaced long before what a till may be alone
        for v in s.scalars(select(ComboVersion).order_by(ComboVersion.turn)):
            v.decided_at -= timedelta(days=30 - v.turn)
    tender(kati, till, order, "card", 400, 400)
    deliver(till)
    assert waiting(shop) == [("sale", "combo")] and nothing_recorded(shop)


@pytest.mark.parametrize("change, reason", [
    (lambda p: p.pop("combos"), "price_mismatch"),
    (lambda p: [r.__setitem__(3, r[3] + by) for r, by in zip(p["combos"], (1, -1))], "price_mismatch"),   # the total holds
    (lambda p: p["combos"].pop(), "price_mismatch"),
    (lambda p: p["combos"][0].__setitem__(2, "someone's words"), "combo"),
    (lambda p: p.update(combos={"1": 1}), "invalid payload"),
    (lambda p: p.update(combos=p["combos"] * 2), "invalid payload"),
    (lambda p: p["combos"][0].__setitem__(0, 9), "invalid payload"),
    (lambda p: p["combos"][0].__setitem__(3, -5), "invalid payload"),
    (lambda p: p["combos"][0].__setitem__(3, 999), "combo"),
], ids=["removed", "a cent moved", "half", "unknown", "not rows", "twice", "line", "negative", "more than it costs"])
def test_a_combo_that_does_not_add_up_waits_and_leaves_nothing(shop, till, kati, change, reason):  # noqa: F811
    [(combo, *_)] = offered(kati, till)
    tender(kati, till, ring(kati, till, combo), "card", 400, 400)
    rewrite(till, change)
    deliver(till)
    [(kind, why)] = waiting(shop)
    assert (kind, why) == ("sale", reason), json.dumps(why)
    assert nothing_recorded(shop)


def test_the_manager_of_a_place_sets_the_combos_of_the_own_place(shop):  # noqa: F811
    w = shop["w"]
    here, there = shop["loc"], w.ids[("t-a", "L2")]
    everywhere = set_up(shop)
    set_up(shop, location=there, name="Mujal")
    with office(shop) as s:
        now, mine = w.clock(), frozenset({here})
        parts = [{"products": [i]} for i in s.scalars(select(Product.id).where(Product.tenant_id == "t-a", Product.sku.in_(("KOHV", "SAI"))))]
        for kw in ({"location_id": None}, {"location_id": there}, {"combo_id": everywhere}):
            with pytest.raises(combos.Forbidden):
                combos.propose(s, "t-a", actor="m", now=now, name="Oma", price_cents=300, parts=parts, places=mine, **kw)
        with pytest.raises(combos.Forbidden):
            combos.set_active(s, "t-a", everywhere, False, now=now, places=mine)
        v = combos.propose(s, "t-a", actor="m", now=now, name="Oma", price_cents=300, parts=parts, places=mine, location_id=here)
        assert {x["location_id"] for x in combos.listed(s, "t-a", viewer="m", places=mine)} == {None, here}
        assert combos.at_till(s, "t-a", there, now, now.date())[0]["name"] == "Hommik"
        combos.decide(s, "t-a", v.id, actor="b", now=now, approve=True)
        assert [x["name"] for x in combos.at_till(s, "t-a", here, now, now.date())] == ["Hommik", "Oma"]
        assert [x["name"] for x in combos.at_till(s, "t-a", there, now, now.date())] == ["Hommik", "Mujal"]
