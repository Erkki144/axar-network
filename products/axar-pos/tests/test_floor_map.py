"""Owner 09.12 ("saalikaart"): the office places the tables of a place on a grid and sets
their seats; the till shows each table where it stands, coloured by what is going on.

The kitchen state of an open bill: ``open`` (nothing in the kitchen), ``kitchen`` (being
made), ``ready`` (ready to take to the table); ``cooking`` and ``partly_paid`` are separate
signals, so a part payment never hides food that is ready (AION review 10.12).
The database holds one active table per square, and a switched-off table never has an open
bill, also under two racing sessions. SQLite and PostgreSQL.
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from axar_pos import orders as orders_mod
from axar_pos.models import DiningTable, Order
from test_kds_in_progress import start
from test_kitchen_routes import loc_id
from test_orders import open_order, send, set_lines
from test_payments import bill, pay


def tables(api):
    return {t["code"]: t for t in api.get("/api/v1/tables").json()}


def admin_tables(api):
    return {t["code"]: t for t in api.get("/api/v1/admin/tables").json()}


def new_table(api, code="T9", name="Terrass 9", **kw):
    return api.post("/api/v1/admin/tables", {"location_id": loc_id(api), "code": code, "name": name, **kw})


def put(api, code, **kw):
    return api.put(f"/api/v1/admin/tables/{admin_tables(api)[code]['id']}", kw)


def test_the_office_adds_and_places_a_table_and_the_till_shows_it(a, app):
    r = new_table(a, seats=4, map_row=2, map_col=3)
    assert r.status_code == 201, r.text
    t = tables(a)["T9"]
    assert (t["name"], t["seats"], t["map_row"], t["map_col"], t["open_order"]) == ("Terrass 9", 4, 2, 3, None)
    assert put(a, "A1", map_row=1, map_col=1, seats=2).status_code == 200
    assert (tables(a)["A1"]["map_row"], tables(a)["A1"]["seats"]) == (1, 2)
    assert put(a, "A1", map_row=None, map_col=None).status_code == 200                 # off the map
    assert tables(a)["A1"]["map_row"] is None and tables(a)["A1"]["seats"] == 2
    assert put(a, "T9", name="Terrass üheksa").json()["map_col"] == 3                  # the rest stays
    from sqlalchemy import select
    from axar_pos.models import AuthEvent
    with app.state.session_factory() as s:
        events = [e.event for e in s.scalars(select(AuthEvent).where(AuthEvent.event.like("table.%")))]
    assert events.count("table.created") == 1 and events.count("table.changed") == 3


def test_the_state_follows_the_bill_and_the_kitchen(a):
    o = set_lines(a, open_order(a, "A1"), [("SAI", 1)]).json()
    t = tables(a)["A1"]["open_order"]
    assert t["state"] == "open" and t["opened_at"]
    tk = send(a, o).json()["ticket"]
    assert tables(a)["A1"]["open_order"]["state"] == "kitchen"
    start(a, tk["id"])
    assert tables(a)["A1"]["open_order"]["state"] == "kitchen"
    a.post(f"/api/v1/kitchen/tickets/{tk['id']}/ready")
    assert tables(a)["A1"]["open_order"]["state"] == "ready"                           # take it to the table
    a.post(f"/api/v1/kitchen/tickets/{tk['id']}/served")
    assert tables(a)["A1"]["open_order"]["state"] == "open"                            # eating
    a.open_drawer()
    due = bill(a, o["id"])["total_cents"]
    assert due > 100 and pay(a, o["id"], "card", 100, due).status_code == 201
    t = tables(a)["A1"]["open_order"]
    assert (t["state"], t["partly_paid"], t["cooking"]) == ("open", True, False)
    assert tables(a)["A2"]["open_order"] is None


def test_the_bars_drink_is_ready_while_the_grill_cooks_and_a_part_payment_hides_neither(a, app):
    from test_kitchen_routes import ready, setup_zoo
    grill, bar = setup_zoo(a, app)
    o = set_lines(a, open_order(a, "A1"), [("SAI", 1), ("KOHV", 1)]).json()
    tk = send(a, o).json()["ticket"]
    t = tables(a)["A1"]["open_order"]
    assert (t["state"], t["cooking"], t["partly_paid"]) == ("kitchen", True, False)
    assert ready(a, tk["id"], bar).status_code == 200                                  # the bar's coffee is done
    t = tables(a)["A1"]["open_order"]
    assert (t["state"], t["cooking"]) == ("ready", True)                               # take the drink, food cooks
    a.open_drawer()
    due = bill(a, o["id"])["total_cents"]
    assert pay(a, o["id"], "card", 100, due).status_code == 201
    t = tables(a)["A1"]["open_order"]
    assert (t["state"], t["cooking"], t["partly_paid"]) == ("ready", True, True)       # nothing hidden
    assert ready(a, tk["id"], grill).status_code == 200
    t = tables(a)["A1"]["open_order"]
    assert (t["state"], t["cooking"], t["partly_paid"]) == ("ready", False, True)
    a.post(f"/api/v1/kitchen/tickets/{tk['id']}/served")
    assert tables(a)["A1"]["open_order"]["state"] == "open"


def test_bad_tables_and_places_are_refused_and_change_nothing(a):
    assert new_table(a, map_row=1, map_col=1).status_code == 201
    assert new_table(a, code="t9").status_code == 409                                   # code, any case
    r = new_table(a, code="T10", map_row=1, map_col=1)
    assert r.status_code == 409 and "Terrass 9" in r.json()["message"]                  # the cell is taken
    assert new_table(a, code="T11", map_row=1).status_code == 422                        # half a place
    for blank in ("   ", " \t "):
        assert new_table(a, code="T14", name=blank).status_code == 422                   # blank after trim
    assert put(a, "A1", name="   ").status_code == 422
    for bad in ({"code": "T 12"}, {"code": ""}, {"name": ""}, {"seats": 0}, {"seats": 51}, {"map_row": 21, "map_col": 1},
                {"map_row": 1, "map_col": 13}, {"map_row": "1", "map_col": 1}, {"code": "T13", "extra": 1}):
        assert new_table(a, **{"code": "T12", **bad}).status_code == 422, bad
    r = put(a, "A1", map_row=1, map_col=1)
    assert r.status_code == 409 and "Terrass 9" in r.json()["message"]
    assert put(a, "A1", map_row=2).status_code == 422
    assert a.put("/api/v1/admin/tables/999999", {"seats": 2}).status_code == 404
    assert not {"T10", "T11", "T12", "T13"} & set(admin_tables(a))
    assert admin_tables(a)["A1"]["map_row"] is None


def test_a_table_with_an_open_bill_is_not_switched_off(a):
    set_lines(a, open_order(a, "A1"), [("SAI", 1)])
    r = put(a, "A1", active=False)
    assert r.status_code == 409 and r.json()["error"] == "table_busy"
    assert "A1" in tables(a)
    assert put(a, "A2", active=False).status_code == 200
    assert "A2" not in tables(a) and admin_tables(a)["A2"]["active"] is False         # the office still sees it
    assert a.post(f"/api/v1/tables/{admin_tables(a)['A2']['id']}/order").status_code == 404
    assert put(a, "A2", active=True).status_code == 200 and "A2" in tables(a)


def test_a_switched_off_table_frees_its_place_on_the_map(a):
    assert put(a, "A1", map_row=1, map_col=1).status_code == 200
    assert put(a, "A1", active=False).status_code == 200
    assert put(a, "A2", map_row=1, map_col=1).status_code == 200
    r = put(a, "A1", active=True)
    assert r.status_code == 409                                                         # A2 stands there now
    assert admin_tables(a)["A1"]["active"] is False


def test_another_tenant_cannot_see_or_change_the_tables(a, b):
    tid = admin_tables(a)["A1"]["id"]
    assert b.put(f"/api/v1/admin/tables/{tid}", {"seats": 9}).status_code == 404
    assert tid not in {t["id"] for t in b.get("/api/v1/admin/tables").json()}
    r = b.post("/api/v1/admin/tables", {"location_id": loc_id(a), "code": "X1", "name": "X"})
    assert r.status_code in (403, 404)
    assert admin_tables(a)["A1"]["seats"] is None


def test_the_server_picks_a_code_and_names_are_trimmed(a):
    r = new_table(a, code=None, name="  Laud 1  ")
    assert r.status_code == 201, r.text
    assert (r.json()["name"], r.json()["code"]) == ("Laud 1", f"P{loc_id(a)}-1")
    r2 = new_table(a, code=None, name="Laud 1")                                         # a name may repeat
    assert r2.status_code == 201 and r2.json()["code"] == f"P{loc_id(a)}-2"


def test_racing_requests_for_one_square_give_one_table(a):
    """Many offices press "Lisa laud" on the same square at once: one table, the rest 409."""
    go = threading.Barrier(8)

    def add(i):
        go.wait()
        return new_table(a, code=f"R{i}", name=f"R {i}", map_row=4, map_col=4)

    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = sorted(r.status_code for r in pool.map(add, range(8)))
    assert codes == [201] + [409] * 7, codes
    assert [t["code"] for t in admin_tables(a).values() if (t["map_row"], t["map_col"]) == (4, 4)].__len__() == 1


@pytest.mark.parametrize("round_", range(4))
def test_switching_off_races_a_till_opening_the_table(a, app, round_):
    """Invariant under load: a switched-off table never has an open bill."""
    tid = admin_tables(a)["A2"]["id"]
    go = threading.Barrier(2)

    def till():
        go.wait()
        return a.post(f"/api/v1/tables/{tid}/order")

    def office():
        go.wait()
        time.sleep(0.003 * round_)
        return a.put(f"/api/v1/admin/tables/{tid}", {"active": False})

    with ThreadPoolExecutor(max_workers=2) as pool:
        opened, off = pool.submit(till), pool.submit(office)
        opened, off = opened.result(), off.result()
    assert {opened.status_code, off.status_code} <= {200, 404, 409}, (opened.text, off.text)
    with app.state.session_factory() as s:
        t = s.get(DiningTable, tid)
        bill_open = s.scalar(select(Order.id).where(Order.table_id == tid, Order.status.in_(("open", "partially_paid"))))
    assert not (t.active is False and bill_open is not None)
    assert (off.status_code == 200) == (t.active is False)
    assert (opened.status_code == 200) == (bill_open is not None)


def _in_thread(fn):
    box = {}

    def run():
        try:
            box["ok"] = fn()
        except Exception as e:  # noqa: BLE001  (the result we assert on)
            box["err"] = e
    th = threading.Thread(target=run)
    th.start()
    return th, box


@pytest.mark.skipif("not __import__('os').environ.get('AXAR_TEST_PG')", reason="row locks: PostgreSQL only")
def test_two_sessions_the_office_switches_off_first_and_the_till_finds_it_off(a, app):
    tid = admin_tables(a)["A2"]["id"]
    f = app.state.session_factory
    with f() as office:
        orders_mod.set_table_active(office, "t-a", tid, False)            # FOR UPDATE, not committed yet

        def till():
            with f() as s:
                return orders_mod.open_order(s, "t-a", tid, "kassa1", orders_mod_now())
        th, box = _in_thread(till)
        time.sleep(0.3)
        assert th.is_alive()                                               # the till waits for the office
        office.commit()
    th.join(5)
    assert isinstance(box.get("err"), orders_mod.NotFound)                 # the table is off: no bill
    with f() as s:
        assert s.scalar(select(Order.id).where(Order.table_id == tid)) is None


@pytest.mark.skipif("not __import__('os').environ.get('AXAR_TEST_PG')", reason="row locks: PostgreSQL only")
def test_two_sessions_the_till_opens_first_and_the_office_is_refused(a, app):
    tid = admin_tables(a)["A2"]["id"]
    f = app.state.session_factory
    with f() as till:
        t = orders_mod.get_table(till, "t-a", tid, lock=True)              # SHARE lock, as open_order takes
        now = orders_mod_now()
        till.add(Order(id="race-order", tenant_id="t-a", location_id=t.location_id, table_id=tid, status="open",
                       version=1, opened_by="kassa1", created_at=now, updated_at=now))
        till.flush()

        def office():
            with f() as s:
                orders_mod.set_table_active(s, "t-a", tid, False)
                s.commit()
        th, box = _in_thread(office)
        time.sleep(0.3)
        assert th.is_alive()                                               # the office waits for the till
        till.commit()
    th.join(5)
    assert isinstance(box.get("err"), orders_mod.TableBusy)
    with f() as s:
        assert s.get(DiningTable, tid).active is True


@pytest.mark.skipif("not __import__('os').environ.get('AXAR_TEST_PG')", reason="index wait: PostgreSQL only")
def test_two_sessions_racing_into_one_square_the_database_refuses_the_second(a, app):
    from sqlalchemy.exc import IntegrityError
    loc = loc_id(a)
    f = app.state.session_factory
    with f() as first:
        first.add(DiningTable(tenant_id="t-a", location_id=loc, code="S1", name="S1", map_row=7, map_col=7))
        first.flush()                                                      # holds the index entry

        def second():
            with f() as s:
                s.add(DiningTable(tenant_id="t-a", location_id=loc, code="S2", name="S2", map_row=7, map_col=7))
                s.commit()
        th, box = _in_thread(second)
        time.sleep(0.3)
        assert th.is_alive()                                               # waits on the unique index
        first.commit()
    th.join(5)
    assert isinstance(box.get("err"), IntegrityError)
    with f() as s:                                                         # a move into it is refused too
        a2 = s.scalar(select(DiningTable).where(DiningTable.tenant_id == "t-a", DiningTable.code == "A2"))
        a2.map_row, a2.map_col = 7, 7
        with pytest.raises(IntegrityError):
            s.commit()
    assert put(a, "A2", map_row=7, map_col=7).status_code == 409


def orders_mod_now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc)
