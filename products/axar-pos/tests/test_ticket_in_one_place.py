"""F198: a ticket finished or taken back while the kitchen's list is being read.

Found by the shared day on PostgreSQL, 30.12: the unfinished and the finished tickets came from two reads,
so a ticket marked ready between them stood on the kitchen screen twice, and one taken back stood nowhere."""

import threading

import pytest
from sqlalchemy import event, update
from test_pickup_display import board, counter_ticket

from axar_pos.models import Kitchen, KitchenTicket, KitchenTicketLine


@pytest.fixture(autouse=True)
def _two_at_once(app):
    if app.state.engine.dialect.name != "postgresql":
        pytest.skip("SQLite does not let one write while another reads; the overlap needs PostgreSQL")


def _between(app, act):
    """Do ``act`` once, right after the first reading of tickets that a request makes."""
    engine, state = app.state.engine, {"done": False}

    def after(conn, cursor, statement, parameters, context, executemany):
        if state["done"] or not statement.lstrip().upper().startswith("SELECT") or "FROM kitchen_tickets" not in statement:
            return
        state["done"] = True
        t = threading.Thread(target=act)          # another person, another connection
        t.start()
        t.join(20)
    event.listen(engine, "after_cursor_execute", after)
    return lambda: (event.remove(engine, "after_cursor_execute", after), state["done"])[1]


def numbers(a, path):
    r = a.get(path)
    assert r.status_code == 200, r.text
    return [t["ticket_no"] for t in r.json()]


def grill(app, tickets):
    """A kitchen of this place that makes everything on these tickets."""
    with app.state.session_factory.begin() as s:
        t = s.get(KitchenTicket, tickets[0]["id"])
        k = Kitchen(tenant_id=t.tenant_id, location_id=t.location_id, name="Grill", created_at=t.created_at)
        s.add(k)
        s.flush()
        s.execute(update(KitchenTicketLine).where(KitchenTicketLine.ticket_id.in_([x["id"] for x in tickets]))
                  .values(kitchen_id=k.id))
        return k.id


@pytest.mark.parametrize("screen", ["the whole place", "one kitchen"])
@pytest.mark.parametrize("action", ["ready", "recall"])
def test_a_ticket_is_on_the_kitchen_screen_exactly_once(app, a, action, screen):
    a.open_drawer()
    first, second = counter_ticket(a), counter_ticket(a)
    path = "/api/v1/kitchen/tickets" + (f"?kitchen_id={grill(app, [first, second])}" if screen == "one kitchen" else "")
    if action == "recall":
        assert a.post(f"/api/v1/kitchen/tickets/{first['id']}/ready").status_code == 200
    want = sorted([first["ticket_no"], second["ticket_no"]])
    got = []
    stop = _between(app, lambda: got.append(a.post(f"/api/v1/kitchen/tickets/{first['id']}/{action}").status_code))
    seen = numbers(a, path)
    assert stop() and got == [200]
    assert sorted(seen) == want
    assert sorted(numbers(a, path)) == want


@pytest.mark.parametrize("action", ["ready", "recall"])
def test_an_order_is_on_the_customers_display_exactly_once(app, a, action):
    a.open_drawer()
    first = counter_ticket(a)
    if action == "recall":
        assert a.post(f"/api/v1/kitchen/tickets/{first['id']}/ready").status_code == 200
    stop = _between(app, lambda: a.post(f"/api/v1/kitchen/tickets/{first['id']}/{action}"))
    seen = board(a)
    assert stop()
    assert seen["preparing"] + seen["ready"] == [first["ticket_no"]]
