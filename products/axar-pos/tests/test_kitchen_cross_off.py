"""One item of a ticket is made while the rest still cooks (owner 30.12, as Odoo's preparation display does)."""
import pytest
from test_kitchen_recall import recall, ticket_events
from test_kitchen_routes import setup_zoo
from test_kds_in_progress import start
from test_orders import open_order, send, set_lines


def tick(api, t, name, done=True, expect=200, **part):
    line = next(ln["line_id"] for ln in t["lines"] if ln["name"] == name)
    r = api.post(f"/api/v1/kitchen/tickets/{t['id']}/lines/{line}/done", {"done": done, **part})
    assert r.status_code == expect, r.text
    return r.json()


def ticket(a, table="A1", goods=(("SAI", 2), ("KOHV", 1))):
    return send(a, set_lines(a, open_order(a, table), list(goods)).json()).json()["ticket"]


def names(t):
    return [ln["name"] for ln in t["lines"]]


def test_the_waiter_is_called_only_when_everything_is_made(a, app):
    t = ticket(a)
    one, two = names(t)
    was = [x["open_order"] for x in a.get("/api/v1/tables").json() if x["open_order"]]
    got = tick(a, t, one)
    assert (got["status"], [ln["crossed"] for ln in got["lines"]], [ln["ready"] for ln in got["lines"]]) == ("in_progress", [True, False], [False, False])
    assert [x["open_order"]["state"] for x in a.get("/api/v1/tables").json() if x["open_order"]] == [was[0]["state"]] != ["ready"]
    n = len(ticket_events(app, t["id"]))
    assert tick(a, t, one) == got and len(ticket_events(app, t["id"])) == n                    # pressed twice: one thing
    assert [ln["crossed"] for ln in tick(a, t, one, done=False)["lines"]] == [False, False]      # not made after all
    tick(a, t, one)
    assert tick(a, t, two)["status"] == "ready"
    assert [x["open_order"]["state"] for x in a.get("/api/v1/tables").json() if x["open_order"]] == ["ready"]
    assert [e[0].split(".")[-1] for e in ticket_events(app, t["id"])] == ["created", "started", "crossed", "crossed", "crossed", "ready"]
    assert tick(a, t, two)["status"] == "ready"                                                  # the answer was lost: again
    assert tick(a, t, two, done=False, expect=409)["error"] == "ticket_done"
    back = recall(a, t["id"]).json()
    assert back["status"] == "new" and not any(ln["crossed"] or ln["started"] for ln in back["lines"])


def test_a_kitchen_ticks_only_its_own_and_finishes_only_its_part(a, app):
    grill, bar = setup_zoo(a, app)
    a.open_drawer()
    sale = a.sell([("SAI", 1), ("KOHV", 1)], 1000).json()
    t = a.post(f"/api/v1/sales/{sale['id']}/kitchen").json()["ticket"]
    food, drink = (next(ln["name"] for ln in t["lines"] if ln["kitchen_id"] == k) for k in (grill, bar))
    tick(a, t, food, expect=404, kitchen_id=bar)
    got = tick(a, t, drink, kitchen_id=bar)
    assert (got["status"], got["ticket_status"]) == ("ready", "in_progress")                     # the bar's part is whole
    assert tick(a, t, food, kitchen_id=grill)["ticket_status"] == "ready"


def test_mark_ready_takes_the_unticked_too_and_start_keeps_the_ticks(a):
    t = ticket(a)
    tick(a, t, names(t)[0])
    assert [ln["crossed"] for ln in start(a, t["id"]).json()["lines"]] == [True, False]
    done = a.post(f"/api/v1/kitchen/tickets/{t['id']}/ready").json()
    assert done["status"] == "ready" and all(ln["ready"] for ln in done["lines"])


def test_what_is_refused(a, b, app):
    t = ticket(a)
    line = t["lines"][0]["line_id"]
    url = f"/api/v1/kitchen/tickets/{t['id']}/lines/{line}/done"
    assert b.post(url, {"done": True}).status_code == 404                                        # another company
    other = ticket(a, "A2")
    assert a.post(f"/api/v1/kitchen/tickets/{t['id']}/lines/{other['lines'][0]['line_id']}/done", {"done": True}).status_code == 404
    for body in ({"done": "yes"}, {"done": 1}, {"done": None}, {"x": 1}):
        assert a.post(url, body).status_code == 422


def test_a_cancelled_item_is_not_ticked(a):
    from test_order_void import void
    o = set_lines(a, open_order(a, "A1"), [("SAI", 1)]).json()
    o = send(a, o).json()["order"]
    assert void(a, o, a.product_id("SAI"), 1).status_code == 201
    vt = next(x for x in a.get("/api/v1/kitchen/tickets").json() if x["void"])
    tick(a, vt, vt["lines"][0]["name"], expect=409)


@pytest.mark.parametrize("round_", range(3))
def test_the_last_two_ticked_at_the_same_moment_make_it_ready(a, app, round_):
    from concurrent.futures import ThreadPoolExecutor
    t = ticket(a)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda n: tick(a, t, n), names(t)))
    mine = next(x for x in a.get("/api/v1/kitchen/tickets").json() if x["id"] == t["id"])
    assert mine["status"] == "ready"
    assert [e[0] for e in ticket_events(app, t["id"])].count("kitchen.ticket.ready") == 1
