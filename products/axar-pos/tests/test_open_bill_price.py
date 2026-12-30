"""F62: an open bill keeps the price its goods were put on it at.

Before: 2 x 2,50 on a table became 6,00 when the price rose to 3,00; after 4,00 was paid and the price fell to
1,50 the bill was -1,00 and could not be closed. Every expected sum is written out here."""

from datetime import timedelta

import pytest
from sqlalchemy import inspect, select
from test_orders import open_order, set_lines
from test_payments import bill, pay
from test_split_bill import split
from test_table_transfer import merge

from axar_pos import catalog, db, reconcile
from axar_pos.models import OrderLine, Product


def reprice(app, clock, cents, sku="KOHV"):
    clock.at += timedelta(minutes=5)
    with app.state.session_factory.begin() as s:
        p = s.scalar(select(Product).where(Product.tenant_id == "t-a", Product.sku == sku))
        v = catalog.propose_price(s, "t-a", product_id=p.id, actor="x", now=clock.at, price_cents=cents,
                                  price_list_id=None, valid_from=None)
        s.flush()
        catalog.approve_price(s, "t-a", v.id, approver="y", now=clock.at)
    clock.at += timedelta(minutes=5)


def order(a, oid):
    return a.get(f"/api/v1/orders/{oid}").json()


def failed(app):
    with app.state.session_factory() as s:
        return [c for c in reconcile.check(s, "t-a")["checks"] if c["status"] == "fail"]


@pytest.mark.parametrize("cents", [300, 150])
def test_a_price_change_does_not_touch_an_open_or_part_paid_bill(a, app, clock, cents):
    a.open_drawer()
    o = set_lines(a, open_order(a, "A1"), [("KOHV", 2)]).json()
    assert pay(a, o["id"], "card", 400, 500).status_code == 201
    reprice(app, clock, cents)
    b = bill(a, o["id"])
    assert (b["total_cents"], b["remaining_cents"]) == (500, 100)
    assert pay(a, o["id"], "card", 100, 500).status_code == 201
    [sale] = a.get("/api/v1/sales").json()
    assert sale["total_cents"] == 500 and failed(app) == []


def test_more_of_it_costs_the_same_and_a_new_line_the_new_price(a, app, clock):
    o = set_lines(a, open_order(a, "A1"), [("KOHV", 1)]).json()
    reprice(app, clock, 300)
    o = set_lines(a, o, [("KOHV", 2)]).json()
    assert bill(a, o["id"])["total_cents"] == 500 and o["lines"][0]["held_price_cents"] == 250
    o = set_lines(a, o, [("SAI", 1)]).json()                       # taken off ...
    o = set_lines(a, o, [("SAI", 1), ("KOHV", 1)]).json()          # ... and ordered again
    assert bill(a, o["id"])["total_cents"] == 199 + 300


def test_the_basket_shows_the_bill_s_own_price(a, b, app, clock):
    o = set_lines(a, open_order(a, "A1"), [("KOHV", 2)]).json()
    reprice(app, clock, 300)
    ask = {"lines": [{"product_id": a.product_id("KOHV"), "quantity": 2}]}
    assert a.post("/api/v1/sales/quote", {**ask, "order_id": o["id"]}).json()["total_cents"] == 500
    assert a.post("/api/v1/sales/quote", ask).json()["total_cents"] == 600                 # a counter sale: today's price
    assert a.post("/api/v1/sales/quote", {"lines": [{**ask["lines"][0], "held_price_cents": 1}]}).status_code == 422
    r = b.post("/api/v1/sales/quote", {"lines": [{"product_id": b.product_id("B-SECRET"), "quantity": 1}], "order_id": o["id"]})
    assert r.status_code == 404


def test_split_goods_keep_their_price_and_different_prices_are_not_joined(a, app, clock):
    o = set_lines(a, open_order(a, "A1"), [("KOHV", 3)]).json()
    reprice(app, clock, 300)
    assert split(a, o, "A2", [("KOHV", 1)]).status_code == 200
    two = {t["code"]: t["open_order"] for t in a.get("/api/v1/tables").json()}["A2"]["id"]
    assert (bill(a, o["id"])["total_cents"], bill(a, two)["total_cents"]) == (500, 250)
    set_lines(a, order(a, two), [("SAI", 1)])
    new = set_lines(a, order(a, two), [("SAI", 1), ("KOHV", 1)]).json()                     # 3,00 there now
    assert (bill(a, o["id"])["total_cents"], bill(a, two)["total_cents"]) == (500, 499)
    # Together on one bill they stay two lines, each at its own price (K7 30.12; until then such bills could not be joined).
    assert split(a, order(a, o["id"]), "A2", [("KOHV", 1)]).status_code == 200
    assert (bill(a, o["id"])["total_cents"], bill(a, two)["total_cents"]) == (250, 749)
    assert merge(a, order(a, o["id"]), order(a, two)).status_code == 200
    kohv = sorted((x["quantity"], x["held_price_cents"]) for x in order(a, two)["lines"] if x["product_id"] == a.product_id("KOHV"))
    assert kohv == [(1, 300), (2, 250)] and bill(a, two)["total_cents"] == 999


def test_a_counter_basket_written_again_takes_the_price_of_now(a, app, clock):
    e = a.post(f"/api/v1/registers/{a.register_id()}/express-order", {}).json()
    o = set_lines(a, e, [("KOHV", 1)]).json()
    reprice(app, clock, 300)
    o = set_lines(a, o, [("KOHV", 1)]).json()
    assert bill(a, o["id"])["total_cents"] == 300


def test_a_price_nobody_approved_is_found_by_the_check(a, app, clock):
    a.open_drawer()
    o = set_lines(a, open_order(a, "A1"), [("KOHV", 2)]).json()
    with app.state.session_factory.begin() as s:
        s.scalar(select(OrderLine)).held_price_cents = 100
    assert pay(a, o["id"], "card", 200, 200).status_code == 201
    assert [c["check"] for c in failed(app)] == ["R14.sale_prices"]


def test_a_bill_from_before_the_upgrade_is_priced_as_before(a, app, clock):
    o = set_lines(a, open_order(a, "A1"), [("KOHV", 2)]).json()
    with app.state.session_factory.begin() as s:
        ln = s.scalar(select(OrderLine))
        ln.held_price_cents = ln.priced_at = None
    reprice(app, clock, 300)
    assert bill(a, o["id"])["total_cents"] == 600


def test_an_older_sqlite_file_gets_the_columns(tmp_path):
    engine = db.make_engine(f"sqlite:///{tmp_path}/old.db")
    db.migrate(engine)
    with engine.begin() as c:
        for name in ("held_price_cents", "priced_at"):
            c.exec_driver_sql(f"ALTER TABLE order_lines DROP COLUMN {name}")
    for _ in range(2):
        db.migrate(engine)
    assert {"held_price_cents", "priced_at"} <= {x["name"] for x in inspect(engine).get_columns("order_lines")}
