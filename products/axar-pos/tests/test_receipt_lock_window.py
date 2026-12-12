"""#60 (owner directive 11.12): keep the tenant receipt counter's lock window short.

The tenant-wide receipt number is gap-free, so its counter row stays locked from the
moment a sale takes its number until commit, and every till of the company queues
on it (scripts/load_outlets.py measured 45 ms held -> ~20 sales/s per tenant). A
counter sale's kitchen ticket used to re-read the sale, its lines, the products'
stations, the register and the kitchen routes INSIDE that window. They are now read
before the drawer and counter locks (orders.CounterTicketPlan); inside the window
only rows are written.

These tests pin that: after the receipt counter statement, no read of products,
kitchens, routes, registers, sales or sale lines - while the ticket, its routing,
the numbering and the journal stay exactly as before. SQLite and PostgreSQL.
"""

from __future__ import annotations

import re
import uuid

from sqlalchemy import event, select

from axar_pos.models import KitchenTicket, Sale
from test_kitchen_routes import setup_zoo
from test_prep_station import station

FORBIDDEN_READS = ("products", "kitchens", "kitchen_routes", "kitchen_tickets", "registers", "sales", "sale_lines")


class Statements:
    def __init__(self, engine):
        self.engine, self.sql = engine, []

    def __enter__(self):
        event.listen(self.engine, "before_cursor_execute", self._on)
        event.listen(self.engine, "commit", self._commit)
        return self

    def __exit__(self, *exc):
        event.remove(self.engine, "before_cursor_execute", self._on)
        event.remove(self.engine, "commit", self._commit)

    def _on(self, _conn, _cursor, statement, _params, _context, _many):
        self.sql.append(" ".join(statement.split()))

    def _commit(self, _conn):
        self.sql.append("COMMIT")

    def after_receipt_counter(self) -> list[str]:
        idx = [i for i, q in enumerate(self.sql) if q.startswith("INSERT INTO tenant_counters")]
        assert idx, "no counter taken"
        rest = self.sql[idx[0] + 1:]        # the first counter of a cash sale is the tenant receipt
        assert "COMMIT" in rest
        return rest[:rest.index("COMMIT")]  # the lock is released at commit


def reads(statements: list[str]) -> set[str]:
    """Tables a plain SELECT reads (INSERT ... SELECT seed sub-queries are writes)."""
    out = set()
    for q in statements:
        if q.startswith("SELECT"):
            out |= set(re.findall(r"\bFROM (\w+)", q)) | set(re.findall(r"\bJOIN (\w+)", q))
    return out


def sell(a, lines, tendered, register="R1"):
    r = a.post("/api/v1/sales/cash", a.sale_body(lines, tendered, register),
               headers={"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text
    return r.json()


def test_a_routed_counter_sale_reads_nothing_while_it_holds_the_receipt_number(a, app):
    grill, bar = setup_zoo(a, app)                      # SAI -> kitchen -> Grill, KOHV -> bar -> Baar
    a.open_drawer()
    sell(a, [("KOHV", 1)], 250)                         # warm-up: first sale seeds the counters
    with Statements(app.state.engine) as st:
        sale = sell(a, [("SAI", 2), ("KOHV", 1)], 1000)
    inside = st.after_receipt_counter()
    assert not reads(inside) & set(FORBIDDEN_READS), [q[:120] for q in inside if q.startswith("SELECT")]

    # ... and the result is what it was before the change
    t = a.post(f"/api/v1/sales/{sale['id']}/kitchen").json()["ticket"]          # replay of the same ticket
    assert {ln["name"]: ln["kitchen"] for ln in t["lines"]} == {"Saiake": "Grill", "Kohv": "Baar"}
    with app.state.session_factory() as s:
        [ticket] = s.scalars(select(KitchenTicket).where(KitchenTicket.sale_id == sale["id"]))
        assert ticket.idempotency_key == f"sale:{sale['id']}" and ticket.kind == "counter"
        assert sorted(s.scalars(select(Sale.receipt_no))) == [1, 2]
    assert (sale["receipt_no"], sale["register_receipt_no"]) == (2, 2)


def test_a_sale_with_nothing_for_the_kitchen_reads_nothing_and_makes_no_ticket(a, app):
    for sku in ("KOHV", "SAI", "RAAMAT"):
        station(app, "t-a", sku, None)
    a.open_drawer()
    sell(a, [("KOHV", 1)], 250)
    with Statements(app.state.engine) as st:
        sale = sell(a, [("KOHV", 2), ("RAAMAT", 1)], 2100)
    inside = st.after_receipt_counter()
    assert not reads(inside) & set(FORBIDDEN_READS)
    assert not any("kitchen" in q for q in inside), [q[:120] for q in inside if "kitchen" in q]
    with app.state.session_factory() as s:
        assert not list(s.scalars(select(KitchenTicket).where(KitchenTicket.sale_id == sale["id"])))


def test_a_till_of_another_place_still_gets_its_default_route_and_unrouted_lines(a, app):
    """R2 has no route of its own: the plan must resolve the place default before the lock."""
    grill, bar = setup_zoo(a, app)
    a.open_drawer(register="R2")
    sale = sell(a, [("SAI", 1), ("KOHV", 1)], 1000, register="R2")
    t = a.post(f"/api/v1/sales/{sale['id']}/kitchen").json()["ticket"]
    assert {ln["name"]: ln["kitchen"] for ln in t["lines"]} == {"Saiake": "Grill", "Kohv": None}
