"""Owner 08.12: the office decides from which till which kitchen (and its printer) makes the items.

One ticket stays one order number for the customer; every LINE carries its kitchen. Each kitchen
screen shows and finishes only its own lines; the order is ready when every kitchen is done
(#68: the bar does not finish the kitchen's food). SQLite and PostgreSQL (RLS).
"""

from sqlalchemy import func, select

from axar_pos.models import OutboxEvent
from test_order_void import void
from test_orders import open_order, send, set_lines
from test_prep_station import station


def loc_id(a):
    return a.get("/api/v1/admin/registers").json()[0]["location"]["id"]


def kitchen(a, name, printer=None):
    r = a.post("/api/v1/admin/kitchens", {"location_id": loc_id(a), "name": name, "printer_name": printer})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def routes(a, rows):
    return a.c.put("/api/v1/admin/kitchen-routes", headers=a.h, json={"location_id": loc_id(a), "routes": [
        {"register_id": a.register_id(reg) if reg else None, "station": st, "kitchen_id": k} for reg, st, k in rows]})


def screen(a, k):
    return a.get(f"/api/v1/kitchen/tickets?kitchen_id={k}").json()


def ready(a, ticket_id, k):
    return a.post(f"/api/v1/kitchen/tickets/{ticket_id}/ready", {"kitchen_id": k})


def setup_zoo(a, app):
    station(app, "t-a", "KOHV", "bar")
    grill, bar = kitchen(a, "Grill", "Grilli printer"), kitchen(a, "Baar", "Baari printer")
    r = routes(a, [("R1", "kitchen", grill), ("R1", "bar", bar), (None, "kitchen", grill)])
    assert r.status_code == 200, r.text
    return grill, bar


def test_one_order_number_each_line_to_its_kitchen_and_printer(a, app):
    grill, bar = setup_zoo(a, app)
    a.open_drawer()
    sale = a.sell([("SAI", 2), ("KOHV", 1)], 1000).json()
    t = a.post(f"/api/v1/sales/{sale['id']}/kitchen").json()["ticket"]
    lines = {ln["name"]: (ln["kitchen"], ln["printer"]) for ln in t["lines"]}
    assert lines == {"Saiake": ("Grill", "Grilli printer"), "Kohv": ("Baar", "Baari printer")}
    g, b = screen(a, grill), screen(a, bar)
    assert [x["ticket_no"] for x in g] == [x["ticket_no"] for x in b] == [t["ticket_no"]]   # same number
    assert [ln["name"] for ln in g[0]["lines"]] == ["Saiake"]
    assert [ln["name"] for ln in b[0]["lines"]] == ["Kohv"]


def test_the_bar_does_not_finish_the_kitchens_food(a, app):
    grill, bar = setup_zoo(a, app)
    a.open_drawer()
    sale = a.sell([("SAI", 1), ("KOHV", 1)], 1000).json()
    t = a.post(f"/api/v1/sales/{sale['id']}/kitchen").json()["ticket"]
    r = ready(a, t["id"], bar)
    assert r.status_code == 200 and r.json()["status"] == "ready" and r.json()["ticket_status"] == "new"
    assert screen(a, grill)[0]["status"] == "new"                       # still cooking at the grill
    assert screen(a, bar)[0]["status"] == "ready"                       # done at the bar
    assert ready(a, t["id"], bar).status_code == 200                    # idempotent
    with app.state.session_factory() as s:
        n = lambda: s.scalar(select(func.count()).select_from(OutboxEvent).where(OutboxEvent.type == "kitchen.ticket.ready"))
        assert n() == 0
    r = ready(a, t["id"], grill)
    assert r.json()["ticket_status"] == "ready"                         # now the order is ready
    with app.state.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(OutboxEvent)
                        .where(OutboxEvent.type == "kitchen.ticket.ready")) == 1
    assert ready(a, t["id"], 999999).status_code == 404                 # unknown kitchen: nothing for it


def test_a_till_without_its_own_route_uses_the_place_default_and_unrouted_lines_reach_every_screen(a, app):
    grill, bar = setup_zoo(a, app)
    a.open_drawer(register="R2")
    sale = a.sell([("SAI", 1), ("KOHV", 1)], 1000, register="R2").json()
    t = a.post(f"/api/v1/sales/{sale['id']}/kitchen").json()["ticket"]
    lines = {ln["name"]: ln["kitchen"] for ln in t["lines"]}
    assert lines == {"Saiake": "Grill", "Kohv": None}                   # no bar default for R2: unrouted
    assert {ln["name"] for ln in screen(a, bar)[0]["lines"]} == {"Kohv"}       # nothing is lost
    assert {ln["name"] for ln in screen(a, grill)[0]["lines"]} == {"Saiake", "Kohv"}


def test_table_bills_use_the_default_and_a_void_goes_to_the_kitchen_that_got_the_item(a, app):
    grill, bar = setup_zoo(a, app)
    routes(a, [(None, "kitchen", grill), (None, "bar", bar)])
    o = send(a, set_lines(a, open_order(a), [("SAI", 2), ("KOHV", 1)]).json()).json()["order"]
    v = void(a, o, a.product_id("KOHV"), 1)
    assert v.status_code == 201, v.text
    assert v.json()["ticket"]["lines"][0]["kitchen"] == "Baar"
    bar_tickets = screen(a, bar)
    assert any(x["void"] for x in bar_tickets) and not any(x["void"] for x in screen(a, grill))


def test_routes_are_validated_and_a_switched_off_kitchen_gets_nothing(a, b, app):
    grill, bar = setup_zoo(a, app)
    assert routes(a, [("R1", "kitchen", grill), ("R1", "kitchen", bar)]).status_code == 422   # one per till+station
    assert routes(a, [("R1", "kitchen", 999999)]).status_code == 422                        # not at this place
    dup = a.post("/api/v1/admin/kitchens", {"location_id": loc_id(a), "name": "grill"})
    assert dup.status_code == 409
    other = b.get("/api/v1/admin/kitchens").json()
    assert other["kitchens"] == [] and other["routes"] == []                                 # tenant B sees none
    r = b.c.put("/api/v1/admin/kitchen-routes", headers=b.h, json={"location_id": loc_id(b), "routes": [
        {"register_id": None, "station": "kitchen", "kitchen_id": grill}]})
    assert r.status_code == 422                                                              # A's kitchen
    off = a.c.put(f"/api/v1/admin/kitchens/{grill}", headers=a.h, json={"active": False})
    assert off.status_code == 200 and off.json()["active"] is False
    a.open_drawer()
    sale = a.sell([("SAI", 1)], 500).json()
    t = a.post(f"/api/v1/sales/{sale['id']}/kitchen").json()["ticket"]
    assert t["lines"][0]["kitchen"] is None                             # unrouted, never lost
    assert [k["name"] for k in a.get("/api/v1/kitchen/kitchens").json()] == ["Baar"]


def test_changing_routes_never_moves_tickets_already_made(a, app):
    grill, bar = setup_zoo(a, app)
    a.open_drawer()
    first = a.sell([("SAI", 1)], 500).json()
    routes(a, [("R1", "kitchen", bar)])
    second = a.sell([("SAI", 1)], 500).json()
    k = {x["sale_id"]: x["lines"][0]["kitchen"] for x in a.get("/api/v1/kitchen/tickets").json()}
    assert (k[first["id"]], k[second["id"]]) == ("Grill", "Baar")


def test_a_place_without_kitchens_works_as_before(a):
    a.open_drawer()
    sale = a.sell([("SAI", 1)], 500).json()
    t = a.post(f"/api/v1/sales/{sale['id']}/kitchen").json()["ticket"]
    assert t["lines"][0]["kitchen"] is None
    r = a.post(f"/api/v1/kitchen/tickets/{t['id']}/ready")
    assert r.status_code == 200 and r.json()["status"] == "ready"
