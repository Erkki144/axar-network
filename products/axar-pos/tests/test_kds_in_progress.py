"""Owner 08.12 ("töös" + taimerid): new → in progress → ready → handed over, and the office
decides when a ticket turns yellow / red on the kitchen screens of a place.

"Alusta" marks this kitchen's open lines started; a new ticket becomes ``in_progress`` with
one ``kitchen.ticket.started`` event. The pickup display keeps it under "Valmistamisel".
SQLite and PostgreSQL (RLS, column grant on started_at).
"""

from test_kitchen_recall import recall, ticket_events
from test_kitchen_routes import loc_id, ready, screen, setup_zoo
from test_orders import open_order, send, set_lines
from test_pickup_display import board, counter_ticket


def start(api, tid, k=None):
    return api.post(f"/api/v1/kitchen/tickets/{tid}/start", {"kitchen_id": k} if k else None)


def test_new_then_in_progress_then_ready_with_one_started_event(a, app):
    t = send(a, set_lines(a, open_order(a, "A1"), [("SAI", 2)]).json()).json()["ticket"]
    r = start(a, t["id"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "in_progress" and all(ln["started"] for ln in r.json()["lines"])
    assert start(a, t["id"]).status_code == 200                                   # idempotent: no 2nd event
    mine = next(x for x in a.get("/api/v1/kitchen/tickets").json() if x["id"] == t["id"])
    assert mine["status"] == "in_progress"                                         # still an open ticket
    assert a.post(f"/api/v1/kitchen/tickets/{t['id']}/ready").json()["status"] == "ready"
    assert ticket_events(app, t["id"]) == [("kitchen.ticket.created", 1), ("kitchen.ticket.started", 2),
                                           ("kitchen.ticket.ready", 3)]
    # "valmis" by mistake: back to the queue as NEW (recalled v1 contract), the cook starts again
    r = recall(a, t["id"])
    assert r.json()["status"] == "new" and not any(ln["started"] for ln in r.json()["lines"])
    assert start(a, t["id"]).json()["status"] == "in_progress"
    assert [e[0] for e in ticket_events(app, t["id"])][-2:] == ["kitchen.ticket.recalled", "kitchen.ticket.started"]


def test_a_done_or_void_ticket_is_not_started(a, app):
    t = send(a, set_lines(a, open_order(a, "A1"), [("SAI", 1)]).json()).json()["ticket"]
    a.post(f"/api/v1/kitchen/tickets/{t['id']}/ready")
    r = start(a, t["id"])
    assert r.status_code == 409 and r.json()["error"] == "ticket_done"
    assert next(x for x in a.get("/api/v1/kitchen/tickets").json() if x["id"] == t["id"])["status"] == "ready"
    from test_order_void import void
    o = set_lines(a, open_order(a, "A2"), [("SAI", 1)]).json()
    o = send(a, o).json()["order"]
    assert void(a, o, a.product_id("SAI"), 1).status_code == 201
    vt = next(x for x in a.get("/api/v1/kitchen/tickets").json() if x["void"])
    r = start(a, vt["id"])
    assert r.status_code == 409 and r.json()["error"] == "ticket_done"
    assert [e for e in ticket_events(app, vt["id"]) if e[0] == "kitchen.ticket.started"] == []


def test_the_bar_starting_its_drink_does_not_start_the_grills_food(a, app):
    grill, bar = setup_zoo(a, app)
    a.open_drawer()
    sale = a.sell([("SAI", 1), ("KOHV", 1)], 1000).json()
    t = a.post(f"/api/v1/sales/{sale['id']}/kitchen").json()["ticket"]
    r = start(a, t["id"], bar)
    assert r.status_code == 200 and r.json()["status"] == "in_progress"
    assert r.json()["ticket_status"] == "in_progress"                              # the order: kitchen is on it
    assert screen(a, grill)[0]["status"] == "new"                                  # the grill has not started
    assert screen(a, bar)[0]["status"] == "in_progress"
    assert ready(a, t["id"], bar).json()["status"] == "ready"
    assert screen(a, grill)[0]["status"] == "new"
    assert start(a, t["id"], 999999).status_code == 404
    started = [e for e in ticket_events(app, t["id"]) if e[0] == "kitchen.ticket.started"]
    assert started == [("kitchen.ticket.started", 2)]
    assert start(a, t["id"], grill).json()["status"] == "in_progress"              # no second ticket event
    assert len([e for e in ticket_events(app, t["id"]) if e[0] == "kitchen.ticket.started"]) == 1


def test_the_pickup_display_shows_a_started_order_as_preparing(a):
    a.open_drawer()
    t = counter_ticket(a)
    start(a, t["id"])
    assert board(a) == {"preparing": [t["ticket_no"]], "ready": []}


def test_the_office_sets_the_timer_and_the_kitchen_screen_reads_it(a):
    assert a.get("/api/v1/kitchen/timers").json()["warn_min"] == 8                 # defaults
    loc = loc_id(a)
    r = a.put("/api/v1/admin/kitchen-timers", {"location_id": loc, "warn_min": 5, "late_min": 12})
    assert r.status_code == 200, r.text
    assert a.get("/api/v1/kitchen/timers").json() == {"location_id": loc, "warn_min": 5, "late_min": 12}
    timers = {x["location_id"]: x for x in a.get("/api/v1/admin/kitchens").json()["timers"]}
    assert (timers[loc]["warn_min"], timers[loc]["late_min"]) == (5, 12)
    for bad in ({"warn_min": 12, "late_min": 12}, {"warn_min": 0, "late_min": 5},
                {"warn_min": 5, "late_min": 241}, {"warn_min": 15, "late_min": 10}):
        assert a.put("/api/v1/admin/kitchen-timers", {"location_id": loc, **bad}).status_code == 422
    assert a.put("/api/v1/admin/kitchen-timers", {"location_id": 999999, "warn_min": 5,
                                                   "late_min": 9}).status_code in (403, 404)
    assert a.get("/api/v1/kitchen/timers").json()["late_min"] == 12                 # unchanged


def test_another_tenant_cannot_start_or_set_timers(a, b):
    t = send(a, set_lines(a, open_order(a, "A1"), [("SAI", 1)]).json()).json()["ticket"]
    assert start(b, t["id"]).status_code == 404
    assert a.get("/api/v1/kitchen/tickets").json()[0]["status"] == "new"
    r = b.put("/api/v1/admin/kitchen-timers", {"location_id": loc_id(a), "warn_min": 1, "late_min": 2})
    assert r.status_code in (403, 404)
    assert a.get("/api/v1/kitchen/timers").json()["warn_min"] == 8

