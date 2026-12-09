"""Owner 09.12 ("saalikaart"): the office places the tables of a place on a grid and sets
their seats; the till shows each table where it stands, coloured by what is going on.

State of an open bill: ``open`` (nothing in the kitchen), ``kitchen`` (being made),
``ready`` (ready to take to the table), ``paying`` (partly paid). SQLite and PostgreSQL.
"""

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
    assert tables(a)["A1"]["open_order"]["state"] == "paying"
    assert tables(a)["A2"]["open_order"] is None


def test_bad_tables_and_places_are_refused_and_change_nothing(a):
    assert new_table(a, map_row=1, map_col=1).status_code == 201
    assert new_table(a, code="t9").status_code == 409                                   # code, any case
    r = new_table(a, code="T10", map_row=1, map_col=1)
    assert r.status_code == 409 and "Terrass 9" in r.json()["message"]                  # the cell is taken
    assert new_table(a, code="T11", map_row=1).status_code == 422                        # half a place
    for bad in ({"code": "T 12"}, {"code": ""}, {"name": ""}, {"seats": 0}, {"seats": 51}, {"map_row": 21, "map_col": 1},
                {"map_row": 1, "map_col": 13}, {"map_row": "1", "map_col": 1}, {"code": "T13", "extra": 1}):
        assert new_table(a, **{"code": "T12", **bad}).status_code == 422, bad
    assert put(a, "A1", map_row=1, map_col=1).status_code == 409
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
