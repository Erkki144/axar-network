"""Mida valmis teha: how many batches of a made good today or tomorrow takes, by plain arithmetic.

Who and when: the person who runs the kitchen, in the evening for tomorrow or in the morning for today. Written first:
- same weekday of four weeks, averaged and rounded up; less what is made; whole batches; the days are shown.
- what the rest of today still takes comes before tomorrow; not after every drawer is closed.
- a new place or a new dish: the last open days; fewer than two days: no advice at all.
- a day when the place was shut is no zero; a day the dish was made but not sold is one; a weekday always shut needs nothing.
- stock below zero is a missing entry, not food to cook twice.
- goods used in another batch or sent to another place are used; written off or counted away are not.
- ingredients of all the advised batches together against the stock; two dishes share one ingredient.
- another warehouse, another company, a manager of another place, a till; nothing is written.
Runs on SQLite and PostgreSQL (AXAR_TEST_PG)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import func, select

from axar_pos.models import AuthEvent, DrawerSession, Register, StockBalance, StockMovement
from test_auth import settings, shop, world  # noqa: F401  (fixtures)
from test_office_places import manager_office
from test_production import KG, YIELD, kitchen, produce  # noqa: F401  (kitchen is a fixture)


def today(world):  # noqa: F811
    from axar_pos.services import business_date_for
    st = world.app.state.settings
    return business_date_for(st.clock(), st)


def move(world, k, item, day, pieces, kind="sale_consumption", wh="w1"):  # noqa: F811
    with world.app.state.session_factory() as s:
        t = s.get(StockBalance, {"item_id": k[item], "warehouse_id": k["w1"]})
        tenant = t.tenant_id if t else s.scalar(select(StockBalance.tenant_id).where(StockBalance.warehouse_id == k["w1"]).limit(1))
        s.add(StockMovement(tenant_id=tenant, item_id=k[item], warehouse_id=k[wh], kind=kind, qty_micro=-pieces * KG, value_cents=0,
                            ref_type="test", ref_id=f"{kind}{day}{item}", ref_line=0, business_date=day,
                            created_at=world.app.state.settings.clock()))
        s.commit()


def weeks(world, k, day, amounts, item="soup"):  # noqa: F811
    """Oldest first: the same weekday 4, 3, 2 and 1 weeks before ``day``. None = the place was shut."""
    for n, q in zip(range(4, 0, -1), amounts):
        if q is not None:
            move(world, k, item, day - timedelta(days=7 * n), q)


def url(**q):
    return "/api/v1/inventory/production/plan?" + "&".join(f"{k}={v}" for k, v in q.items())


def plan(k, ahead=1, wh="w1", who=None):  # noqa: F811
    r = (who or k["adm"]).get(url(warehouse_id=k[wh], ahead=ahead))
    assert r.status_code == 200, r.text
    return r.json()


def soup(k, **kw):  # noqa: F811
    return next(x for x in plan(k, **kw)["make"] if x["item_id"] == k["soup"])


def test_the_same_weekday_less_what_is_made_in_whole_batches(kitchen, world):  # noqa: F811
    tomorrow = today(world) + timedelta(days=1)
    weeks(world, kitchen, tomorrow, (18, 22, 20, 21))                    # 81 / 4 = 20.25
    row = soup(kitchen)
    assert (row["usual_micro"], row["have_micro"], row["need_micro"], row["batches"]) == (20_250_000, 0, 20_250_000, 3)
    assert row["basis"] == "weekday" and [d["qty_micro"] // KG for d in row["days"]] == [18, 22, 20, 21]
    assert row["days"][-1]["date"] == str(tomorrow - timedelta(days=7))
    assert produce(kitchen["adm"], kitchen, batches=1).status_code == 201
    assert (soup(kitchen)["need_micro"], soup(kitchen)["batches"]) == (10_250_000, 2)
    assert produce(kitchen["adm"], kitchen, batches=2).status_code == 201
    assert (soup(kitchen)["need_micro"], soup(kitchen)["batches"]) == (0, 0)


def test_the_rest_of_today_comes_before_tomorrow(kitchen, world):  # noqa: F811
    now = today(world)
    weeks(world, kitchen, now, (10, 10, 10, 10))
    weeks(world, kitchen, now + timedelta(days=1), (20, 20, 20, 20))
    assert (soup(kitchen, ahead=0)["need_micro"], soup(kitchen)["need_micro"]) == (10 * KG, 30 * KG)
    move(world, kitchen, "soup", now, 4)
    row = soup(kitchen)
    assert (row["rest_of_today_micro"], row["need_micro"]) == (0, 20 * KG)   # sold and no drawer open: the day is over
    with world.app.state.session_factory() as s:
        reg = s.scalar(select(Register).where(Register.location_id == s.scalar(
            select(Register.location_id).join(StockBalance, StockBalance.warehouse_id == kitchen["w1"]).where(
                Register.tenant_id == StockBalance.tenant_id).order_by(Register.id).limit(1))).order_by(Register.id))
        s.add(DrawerSession(tenant_id=reg.tenant_id, register_id=reg.id, opened_by="x", opening_float_cents=0,
                            opened_at=world.app.state.settings.clock()))
        s.commit()
    row = soup(kitchen)
    assert (row["rest_of_today_micro"], row["need_micro"]) == (6 * KG, 26 * KG)
    row = soup(kitchen, ahead=0)
    assert (row["used_today_micro"], row["need_micro"]) == (4 * KG, 6 * KG)
    move(world, kitchen, "soup", now, 9, kind="production_consumption")      # more than usual already: nothing negative
    assert soup(kitchen, ahead=0)["need_micro"] == 0 and soup(kitchen)["rest_of_today_micro"] == 0


def test_a_shut_day_is_no_zero_and_a_day_without_a_buyer_is(kitchen, world):  # noqa: F811
    tomorrow = today(world) + timedelta(days=1)
    weeks(world, kitchen, tomorrow, (12, None, None, 20))
    assert soup(kitchen)["usual_micro"] == 16 * KG
    move(world, kitchen, "pot", tomorrow - timedelta(days=14), 1)           # open, nobody took soup
    assert soup(kitchen)["usual_micro"] == -(-32 * KG // 3)


def test_a_new_dish_uses_the_last_open_days_and_one_day_is_no_advice(kitchen, world):  # noqa: F811
    now = today(world)
    for n in range(1, 29):
        move(world, kitchen, "pot", now - timedelta(days=n), 1)             # an old place, open every day
    got = plan(kitchen)
    assert got["make"] == [] and [x["name"] for x in got["unknown"]] == ["Supp portsjon"]
    move(world, kitchen, "soup", now - timedelta(days=1), 9)
    assert plan(kitchen)["make"] == []
    move(world, kitchen, "soup", now - timedelta(days=3), 3)                # sold on the 1st and 3rd of its three days
    row = soup(kitchen)
    assert (row["basis"], row["usual_micro"], len(row["days"])) == ("recent", 4 * KG, 3)


def test_only_the_last_seven_open_days_stand_for_a_new_place(kitchen, world):  # noqa: F811
    now = today(world)
    for n in range(1, 7):
        move(world, kitchen, "soup", now - timedelta(days=n), 7)
    row = soup(kitchen, ahead=0)
    assert (row["basis"], row["usual_micro"], len(row["days"])) == ("recent", 7 * KG, 6)
    for n in (8, 9):
        move(world, kitchen, "soup", now - timedelta(days=n), 700)          # the 8th open day is not looked at
    assert soup(kitchen, ahead=0)["usual_micro"] == -(-(6 * 7 + 700) * KG // 7)


def test_a_weekday_the_place_never_works_needs_nothing(kitchen, world):  # noqa: F811
    now = today(world)
    tomorrow = now + timedelta(days=1)
    for n in range(1, 28):
        if (tomorrow - (now - timedelta(days=n))).days % 7:
            move(world, kitchen, "soup", now - timedelta(days=n), 10)
    row = soup(kitchen)
    assert (row["basis"], row["usual_micro"]) == ("closed", 0)
    assert soup(kitchen, ahead=0)["usual_micro"] == 10 * KG


def test_stock_below_zero_is_not_cooked_twice(kitchen, world):  # noqa: F811
    weeks(world, kitchen, today(world) + timedelta(days=1), (10, 10, 10, 10))
    assert produce(kitchen["adm"], kitchen, batches=1).status_code == 201
    with world.app.state.session_factory() as s:
        s.get(StockBalance, {"item_id": kitchen["soup"], "warehouse_id": kitchen["w1"]}).qty_micro = -5 * KG
        s.commit()
    row = soup(kitchen)
    assert (row["have_micro"], row["need_micro"], row["batches"]) == (-5 * KG, 10 * KG, 1)


def test_what_counts_as_used(kitchen, world):  # noqa: F811
    day = today(world) - timedelta(days=6)                                  # tomorrow a week earlier
    weeks(world, kitchen, day + timedelta(days=7), (None, None, 2, 2))
    move(world, kitchen, "soup", day, 4, kind="production_consumption")
    move(world, kitchen, "soup", day, 6, kind="transfer_out")
    move(world, kitchen, "soup", day, 50, kind="write_off")
    move(world, kitchen, "soup", day, 50, kind="count_loss")
    move(world, kitchen, "soup", day, -50, kind="production_output")
    assert [d["qty_micro"] // KG for d in soup(kitchen)["days"]] == [2, 12]


def test_the_ingredients_of_everything_advised_together(kitchen, world):  # noqa: F811
    k, adm = kitchen, kitchen["adm"]
    k["mash"] = adm.post("/api/v1/inventory/items", {"sku": "PYREE", "name": "Püree", "kind": "finished", "uom": "kg"}).json()["id"]
    r = adm.post("/api/v1/inventory/recipes", {"output_item_id": k["mash"], "valid_from": "2026-01-01", "yield_micro": 5 * KG,
                                               "lines": [{"item_id": k["pot"], "qty_micro": 6 * KG}]})
    assert r.status_code == 201, r.text
    tomorrow = today(world) + timedelta(days=1)
    weeks(world, k, tomorrow, (10, 10, 10, 10))                             # 1 batch: 2 kg of the 10 kg
    assert plan(k)["short"] == []
    weeks(world, k, tomorrow, (6, 6, 6, 6), item="mash")                    # 2 batches: 12 kg more
    got = plan(k)
    assert [(x["name"], x["batches"]) for x in got["make"]] == [("Püree", 2), ("Supp portsjon", 1)]
    assert [(x["name"], x["need_micro"], x["short_micro"], x["made_here"]) for x in got["short"]] == [("Kartul", 14 * KG, 4 * KG, False)]


def test_each_warehouse_place_and_company_for_itself(kitchen, world, shop):  # noqa: F811
    k = kitchen
    tomorrow = today(world) + timedelta(days=1)
    weeks(world, k, tomorrow, (10, 10, 10, 10))
    assert [x["item_id"] for x in plan(k, wh="w2")["unknown"]] == [k["soup"]]
    boss = manager_office(shop, world, shop["manager"])
    codes = sorted(boss.get(url(warehouse_id=k[w])).status_code for w in ("w1", "w2"))
    assert codes == [200, 403]
    assert world.admin(tenant="t-b").get(url(warehouse_id=k["w1"])).status_code == 404
    assert shop["till"].get(url(warehouse_id=k["w1"])).status_code in (401, 403)
    assert k["adm"].get(url(warehouse_id=999_999)).status_code == 404
    assert k["adm"].get(url(warehouse_id=k["w1"], ahead=2)).status_code == 422
    assert k["adm"].get(url(warehouse_id=k["w1"], ahead=-1)).status_code == 422


def test_goods_made_in_another_warehouse_are_not_here(kitchen, world):  # noqa: F811
    weeks(world, kitchen, today(world) + timedelta(days=1), (10, 10, 10, 10))
    assert produce(kitchen["adm"], kitchen, batches=3, wh="w2").status_code == 201
    row = soup(kitchen)
    assert (row["have_micro"], row["batches"]) == (0, 1)


def test_a_day_that_is_not_over_is_no_usual_day(kitchen, world):  # noqa: F811
    for n, q in ((3, 10), (2, 10), (0, 1)):
        move(world, kitchen, "soup", today(world) - timedelta(days=n), q)
    row = soup(kitchen)
    assert (row["basis"], row["usual_micro"], len(row["days"])) == ("recent", 10 * KG, 2)


def test_goods_out_of_use_and_a_recipe_of_tomorrow_are_left_out_and_nothing_is_written(kitchen, world):  # noqa: F811
    k = kitchen
    weeks(world, k, today(world) + timedelta(days=1), (10, 10, 10, 10))
    r = k["adm"].post("/api/v1/inventory/recipes", {"output_item_id": k["soup"], "valid_from": str(today(world) + timedelta(days=1)),
                                                     "yield_micro": 3 * KG, "lines": [{"item_id": k["pot"], "qty_micro": KG}]})
    assert r.status_code == 201, r.text
    def rows():
        with world.app.state.session_factory() as s:
            return [s.scalar(select(func.count()).select_from(t)) for t in (StockMovement, StockBalance, AuthEvent)]
    before = rows()
    assert soup(k)["yield_micro"] == YIELD                                  # what „Toota“ would use now
    assert rows() == before
