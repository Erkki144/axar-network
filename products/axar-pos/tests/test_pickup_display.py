"""Owner 08.12: order numbers on the customer display at the counter ("Tellimus #12 valmis").

Counter (express) orders of THIS place: "Valmistamisel" while the kitchen works, "Valmis"
when ready, gone when handed over ("välja antud"). Numbers only. SQLite and PostgreSQL.
"""

from sqlalchemy import select

from axar_pos.models import OutboxEvent
from test_kitchen_recall import recall, ticket_events
from test_orders import open_order, send, set_lines


def counter_ticket(api, items=(("SAI", 1),)):
    sale = api.sell(list(items), 1000).json()
    return api.post(f"/api/v1/sales/{sale['id']}/kitchen").json()["ticket"]


def board(api):
    r = api.get("/api/v1/kitchen/pickup")
    assert r.status_code == 200, r.text
    return r.json()


def served(api, tid):
    return api.post(f"/api/v1/kitchen/tickets/{tid}/served")


def test_a_counter_order_moves_from_preparing_to_ready_to_gone(a, app):
    a.open_drawer()
    t1, t2 = counter_ticket(a), counter_ticket(a)
    assert board(a) == {"preparing": [t1["ticket_no"], t2["ticket_no"]], "ready": []}
    a.post(f"/api/v1/kitchen/tickets/{t2['id']}/ready")
    assert board(a) == {"preparing": [t1["ticket_no"]], "ready": [t2["ticket_no"]]}
    r = served(a, t2["id"])
    assert r.status_code == 200 and r.json()["status"] == "served"
    assert board(a) == {"preparing": [t1["ticket_no"]], "ready": []}
    assert served(a, t2["id"]).status_code == 200                                # idempotent
    assert [e[0] for e in ticket_events(app, t2["id"])] == [
        "kitchen.ticket.created", "kitchen.ticket.ready", "kitchen.ticket.served"]
    kds = {x["id"]: x["status"] for x in a.get("/api/v1/kitchen/tickets").json()}
    assert kds[t2["id"]] == "served" and kds[t1["id"]] == "new"                   # still in the KDS history


def test_only_a_ready_order_is_handed_over_and_a_served_one_is_not_recalled(a, app):
    a.open_drawer()
    t = counter_ticket(a)
    r = served(a, t["id"])
    assert r.status_code == 409 and r.json()["error"] == "ticket_not_ready"
    a.post(f"/api/v1/kitchen/tickets/{t['id']}/ready")
    assert served(a, t["id"]).status_code == 200
    r = recall(a, t["id"])
    assert r.status_code == 409 and r.json()["error"] == "ticket_served"
    again = a.post(f"/api/v1/kitchen/tickets/{t['id']}/ready")                   # a late tap changes nothing
    assert again.status_code == 200 and again.json()["status"] == "served"
    with app.state.session_factory() as s:
        assert s.scalar(select(OutboxEvent).where(OutboxEvent.type == "kitchen.ticket.served")) is not None


def test_table_orders_and_other_tenants_are_not_on_the_board(a, b):
    a.open_drawer()
    send(a, set_lines(a, open_order(a, "A1"), [("SAI", 1)]).json())               # a table order: no number shown
    t = counter_ticket(a)
    assert board(a)["preparing"] == [t["ticket_no"]]
    assert board(b) == {"preparing": [], "ready": []}
    assert served(b, t["id"]).status_code == 404
    assert "Saiake" not in str(board(a))                                          # numbers only, no items
