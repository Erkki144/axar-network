"""Owner 08.12 ("kutsu tagasi"): a cook tapped "valmis" by mistake – the ticket comes back.

A kitchen screen reopens only its own lines; a finished ticket goes back to "new" with one
``kitchen.ticket.recalled`` event, and can be ready again (a new event, higher aggregate
version). SQLite and PostgreSQL (RLS).
"""

from sqlalchemy import select

from axar_pos.models import OutboxEvent
from test_kitchen_routes import ready, screen, setup_zoo
from test_orders import open_order, send, set_lines


def recall(api, ticket_id, k=None):
    return api.post(f"/api/v1/kitchen/tickets/{ticket_id}/recall", {"kitchen_id": k} if k else None)


def ticket_events(app, ticket_id):
    with app.state.session_factory() as s:
        return [(e.type, e.aggregate_version) for e in s.scalars(
            select(OutboxEvent).where(OutboxEvent.aggregate_id == ticket_id).order_by(OutboxEvent.recorded_seq))]


def test_a_finished_ticket_comes_back_and_can_be_finished_again(a, app):
    o = set_lines(a, open_order(a, "A1"), [("SAI", 2)]).json()
    t = send(a, o).json()["ticket"]
    assert a.post(f"/api/v1/kitchen/tickets/{t['id']}/ready").json()["status"] == "ready"
    r = recall(a, t["id"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "new" and all(not ln["ready"] for ln in r.json()["lines"])
    mine = next(x for x in a.get("/api/v1/kitchen/tickets").json() if x["id"] == t["id"])
    assert mine["status"] == "new"
    assert recall(a, t["id"]).status_code == 200                                # idempotent: nothing more
    assert a.post(f"/api/v1/kitchen/tickets/{t['id']}/ready").json()["status"] == "ready"
    assert ticket_events(app, t["id"]) == [("kitchen.ticket.created", 1), ("kitchen.ticket.ready", 2),
                                           ("kitchen.ticket.recalled", 3), ("kitchen.ticket.ready", 4)]


def test_the_bar_reopens_only_its_own_line(a, app):
    grill, bar = setup_zoo(a, app)
    a.open_drawer()
    sale = a.sell([("SAI", 1), ("KOHV", 1)], 1000).json()
    t = a.post(f"/api/v1/sales/{sale['id']}/kitchen").json()["ticket"]
    assert ready(a, t["id"], bar).json()["ticket_status"] == "new"
    assert ready(a, t["id"], grill).json()["ticket_status"] == "ready"
    r = recall(a, t["id"], bar)
    assert r.status_code == 200 and r.json()["status"] == "new" and r.json()["ticket_status"] == "new"
    assert screen(a, grill)[0]["status"] == "ready"                              # the grill's food stays done
    assert screen(a, bar)[0]["status"] == "new"
    assert [e for e in ticket_events(app, t["id"]) if e[0] != "kitchen.ticket.created"] == [
        ("kitchen.ticket.ready", 2), ("kitchen.ticket.recalled", 3)]
    assert recall(a, t["id"], 999999).status_code == 404                         # nothing for that kitchen


def test_recall_before_anything_is_done_changes_nothing(a, app):
    t = send(a, set_lines(a, open_order(a, "A1"), [("SAI", 1)]).json()).json()["ticket"]
    r = recall(a, t["id"])
    assert r.status_code == 200 and r.json()["status"] == "new"
    assert ticket_events(app, t["id"]) == [("kitchen.ticket.created", 1)]


def test_another_tenant_cannot_recall(a, b):
    t = send(a, set_lines(a, open_order(a, "A1"), [("SAI", 1)]).json()).json()["ticket"]
    a.post(f"/api/v1/kitchen/tickets/{t['id']}/ready")
    assert recall(b, t["id"]).status_code == 404
    assert next(x for x in a.get("/api/v1/kitchen/tickets").json() if x["id"] == t["id"])["status"] == "ready"
