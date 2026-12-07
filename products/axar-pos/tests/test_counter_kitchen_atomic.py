"""#68 P0 (owner 07.12): a paid counter order reaches the kitchen even if the till dies
right after the payment. The ticket is written in the SAME transaction as the sale:

- no paid counter sale with station items exists without its ticket (and no ticket without a sale);
- exactly one ticket and one order number per sale, also on retries and replays;
- only products marked for a station (office card: "Valmistuskoht: köök / baar") go on the
  ticket; a sale with none of them makes no ticket; notes are kept;
- a table bill is NOT re-sent from its receipt (its items went from the open bill).
SQLite and PostgreSQL (RLS).
"""

import uuid

from sqlalchemy import func, select

from axar_pos.models import KitchenTicket, Sale
from test_payments import pay
from test_prep_station import express, express_lines, station


def tickets_for(app, sale_id):
    with app.state.session_factory() as s:
        return list(s.scalars(select(KitchenTicket).where(KitchenTicket.sale_id == sale_id)))


def test_the_ticket_exists_when_the_cash_payment_answers_without_any_further_call(a, app):
    a.open_drawer()
    body = a.sale_body([("SAI", 2), ("KOHV", 1)], 1000)
    body["lines"][0]["note"] = "kaasa"
    r = a.post("/api/v1/sales/cash", body, headers={"Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201, r.text
    # the till "closes" here: it never calls /kitchen
    [t] = tickets_for(app, r.json()["id"])
    assert t.kind == "counter" and t.status == "new" and t.order_id is None
    assert sorted((ln.name, ln.quantity, ln.note) for ln in t.lines) == [("Kohv", 1, None), ("Saiake", 2, "kaasa")]
    kds = a.get("/api/v1/kitchen/tickets").json()
    assert [x["ticket_no"] for x in kds if x["sale_id"] == r.json()["id"]] == [t.ticket_no]


def test_a_retried_payment_and_the_tills_call_make_no_second_ticket(a, app):
    a.open_drawer()
    key = str(uuid.uuid4())
    first = a.sell([("SAI", 1)], 500, key=key)
    again = a.sell([("SAI", 1)], 500, key=key)                      # lost answer, same key
    assert (first.status_code, again.status_code) == (201, 200)
    sale_id = first.json()["id"]
    r1 = a.post(f"/api/v1/sales/{sale_id}/kitchen")
    r2 = a.post(f"/api/v1/sales/{sale_id}/kitchen")
    assert (r1.status_code, r2.status_code) == (200, 200)
    assert r1.json()["ticket"]["ticket_no"] == r2.json()["ticket"]["ticket_no"]
    assert len(tickets_for(app, sale_id)) == 1


def test_only_items_marked_for_a_station_go_and_unmarked_sales_make_no_ticket(a, app):
    a.open_drawer()
    station(app, "t-a", "RAAMAT", None)                              # office card: "puudub"
    mixed = a.sell([("RAAMAT", 1), ("SAI", 1)], 2000).json()
    [t] = tickets_for(app, mixed["id"])
    assert [ln.name for ln in t.lines] == ["Saiake"]
    only_book = a.sell([("RAAMAT", 1)], 2000)
    assert only_book.status_code == 201
    assert tickets_for(app, only_book.json()["id"]) == []
    r = a.post(f"/api/v1/sales/{only_book.json()['id']}/kitchen")
    assert r.status_code in (409, 422) and r.json()["error"] == "nothing_to_send"


def test_an_express_card_bill_writes_its_ticket_with_the_sale(a, app):
    a.open_drawer()
    o = express_lines(a, express(a), [("SAI", 1)])
    paid = pay(a, o["id"], "card", 199, 199)
    assert paid.status_code == 201, paid.text
    assert len(tickets_for(app, paid.json()["bill"]["sale_id"])) == 1


def test_a_table_bill_gets_no_ticket_from_its_receipt(a, app):
    from test_orders import open_order, send, set_lines
    a.open_drawer()
    o = set_lines(a, open_order(a), [("SAI", 1)]).json()
    assert send(a, o).status_code == 201
    sale_id = pay(a, o["id"], "card", 199, 199).json()["bill"]["sale_id"]
    assert tickets_for(app, sale_id) == []                           # its ticket belongs to the order


def test_every_paid_counter_sale_with_station_items_has_exactly_one_ticket(a, app):
    a.open_drawer()
    for n in range(1, 6):
        assert a.sell([("SAI", n)], 2000).status_code == 201
    with app.state.session_factory() as s:
        sales = s.scalar(select(func.count()).select_from(Sale).where(Sale.tenant_id == "t-a"))
        tickets = s.scalar(select(func.count()).select_from(KitchenTicket)
                           .where(KitchenTicket.tenant_id == "t-a", KitchenTicket.kind == "counter"))
        assert sales == tickets == 5
        nos = list(s.scalars(select(KitchenTicket.ticket_no).where(KitchenTicket.tenant_id == "t-a")))
        assert len(set(nos)) == 5
