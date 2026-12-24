"""24.12 audit: a screen on "Baar" shows only drinks, so "Märgi valmis" there finishes only drinks.

Places without named kitchens use the station filter. Before, the whole ticket was marked and the
kitchen's food disappeared as ready. SQLite and PostgreSQL (RLS).
"""

import pytest

from test_kitchen_routes import setup_zoo
from test_orders import open_order, send, set_lines
from test_prep_station import station


def ticket(a, app):
    station(app, "t-a", "KOHV", "bar")
    o = set_lines(a, open_order(a), [("SAI", 1), ("KOHV", 1)]).json()
    return send(a, o).json()["ticket"]["id"]


def tap(a, tid, what, **body):
    return a.post(f"/api/v1/kitchen/tickets/{tid}/{what}", body or None)


def lines(r, key):
    assert r.status_code == 200, r.text
    return {ln["name"]: ln[key] for ln in r.json()["lines"]}


def test_the_bar_station_finishes_only_the_drinks(a, app):
    tid = ticket(a, app)
    r = tap(a, tid, "start", station="bar")
    assert lines(r, "started") == {"Saiake": False, "Kohv": True}
    r = tap(a, tid, "ready", station="bar")
    assert lines(r, "ready") == {"Saiake": False, "Kohv": True}
    assert r.json()["ticket_status"] == "in_progress"               # the food is still being made
    r = tap(a, tid, "ready", station="kitchen")
    assert r.json()["ticket_status"] == "ready"


def test_the_bar_station_takes_back_only_its_drinks(a, app):
    tid = ticket(a, app)
    tap(a, tid, "ready")
    r = tap(a, tid, "recall", station="bar")
    assert lines(r, "ready") == {"Saiake": True, "Kohv": False} and r.json()["ticket_status"] == "new"


def test_a_station_with_nothing_on_the_ticket_is_refused(a, app):
    station(app, "t-a", "KOHV", "bar")
    o = set_lines(a, open_order(a), [("SAI", 1)]).json()
    tid = send(a, o).json()["ticket"]["id"]
    for what in ("start", "ready", "recall"):
        assert tap(a, tid, what, station="bar").status_code == 404
    assert tap(a, tid, "ready", station="terrass").status_code == 422
    assert tap(a, tid, "ready").json()["ticket_status"] == "ready"   # one-screen place: as before


@pytest.mark.parametrize("what", ["start", "ready"])
def test_kitchen_and_station_together_mean_both(a, app, what):
    grill, _ = setup_zoo(a, app)
    a.open_drawer()
    sale = a.sell([("SAI", 1), ("KOHV", 1)], 1000).json()
    tid = a.post(f"/api/v1/sales/{sale['id']}/kitchen").json()["ticket"]["id"]
    assert tap(a, tid, what, kitchen_id=grill, station="bar").status_code == 404   # the grill makes no drinks
    assert tap(a, tid, what, kitchen_id=grill, station="kitchen").status_code == 200
