"""Owner 07.12 ("kööki infot ei saa saata"): each product is routed to where it is made.

A real restaurant POS sends an item to its prep station (kitchen, bar) and never prints counter items
(bottled water, a book) on a kitchen ticket. The express (counter) sale can now also reach the kitchen.
Runs on SQLite and PostgreSQL (RLS).
"""

from sqlalchemy import select, update

from axar_pos.models import Product
from test_express_card import express
from test_express_card import set_lines as express_lines
from test_orders import open_order, send, set_lines
from test_payments import pay


def station(app, tenant, sku, value):
    with app.state.session_factory.begin() as s:
        s.execute(update(Product).where(Product.tenant_id == tenant, Product.sku == sku).values(prep_station=value))


def test_only_items_made_somewhere_go_on_the_ticket_with_their_station(a, app):
    station(app, "t-a", "KOHV", "bar")
    station(app, "t-a", "RAAMAT", None)                                  # handed over at the counter
    o = set_lines(a, open_order(a), [("KOHV", 2), ("SAI", 1), ("RAAMAT", 1)]).json()
    r = send(a, o)
    assert r.status_code == 201, r.text
    lines = sorted((ln["name"], ln["quantity"], ln["station"]) for ln in r.json()["ticket"]["lines"])
    assert lines == [("Kohv", 2, "bar"), ("Saiake", 1, "kitchen")]       # the book is not on it
    o = r.json()["order"]
    book = next(ln for ln in o["lines"] if ln["product_id"] == a.product_id("RAAMAT"))
    assert book["sent_quantity"] == 0                                    # never locked as "in the kitchen"
    o = set_lines(a, o, [("KOHV", 2), ("SAI", 1)]).json()               # so it can still be removed
    assert all(ln["product_id"] != a.product_id("RAAMAT") for ln in o["lines"])


def test_a_paid_table_order_cannot_be_sent(a, app):
    """A paid table bill is closed; nothing more goes to the kitchen from it."""
    a.open_drawer()
    o = set_lines(a, open_order(a), [("SAI", 1)]).json()
    assert pay(a, o["id"], "card", 199, 199).status_code == 201
    o = a.get(f"/api/v1/orders/{o['id']}").json()
    r = send(a, o)
    assert r.status_code == 409 and r.json()["error"] == "order_not_open"


def test_a_counter_only_order_has_nothing_to_send(a, app):
    station(app, "t-a", "RAAMAT", None)
    o = set_lines(a, open_order(a), [("RAAMAT", 2)]).json()
    r = send(a, o)
    assert r.status_code == 409 and r.json()["error"] == "nothing_to_send"


def kitchen_from_sale(api, sale_id):
    return api.post(f"/api/v1/sales/{sale_id}/kitchen")


def test_express_card_sale_reaches_the_kitchen_after_payment_exactly_once(a, app):
    """Quick-service pattern: pay at the counter, then the order appears on the kitchen screen."""
    a.open_drawer()
    station(app, "t-a", "RAAMAT", None)
    o = express_lines(a, express(a), [("SAI", 2), ("RAAMAT", 1)])
    paid = pay(a, o["id"], "card", 2 * 199 + 1599, 2 * 199 + 1599)
    sale_id = paid.json()["bill"]["sale_id"]
    assert paid.status_code == 201 and sale_id, paid.text
    r = kitchen_from_sale(a, sale_id)                                    # #68: already written with the sale
    assert r.status_code == 200, r.text
    t = r.json()["ticket"]
    assert t["express"] is True and t["sale_id"] == sale_id and t["order_id"] is None
    assert [(ln["name"], ln["quantity"], ln["station"]) for ln in t["lines"]] == [("Saiake", 2, "kitchen")]
    again = kitchen_from_sale(a, sale_id)                                # lost answer, retried
    assert again.status_code == 200 and again.json()["ticket"]["id"] == t["id"]
    assert sum(1 for x in a.get("/api/v1/kitchen/tickets").json() if x["sale_id"] == sale_id) == 1


def test_express_cash_sale_reaches_the_kitchen(a, app):
    a.open_drawer()
    sale = a.sell([("KOHV", 1), ("SAI", 1)], 500).json()
    t = kitchen_from_sale(a, sale["id"]).json()["ticket"]
    assert sorted((ln["name"], ln["quantity"]) for ln in t["lines"]) == [("Kohv", 1), ("Saiake", 1)]
    assert t["table_name"].startswith("Leti tellimus")


def test_a_table_bill_is_never_sent_again_from_its_receipt(a, app):
    a.open_drawer()
    o = set_lines(a, open_order(a), [("SAI", 1)]).json()
    assert send(a, o).status_code == 201
    sale_id = pay(a, o["id"], "card", 199, 199).json()["bill"]["sale_id"]
    r = kitchen_from_sale(a, sale_id)
    assert r.status_code == 409 and r.json()["error"] == "table_sale"


def test_counter_only_sale_has_nothing_to_send_and_foreign_sales_are_hidden(a, b, app):
    a.open_drawer()
    station(app, "t-a", "RAAMAT", None)
    sale = a.sell([("RAAMAT", 1)], 2000).json()
    r = kitchen_from_sale(a, sale["id"])
    assert r.status_code == 409 and r.json()["error"] == "nothing_to_send"
    assert kitchen_from_sale(b, sale["id"]).status_code == 404            # another tenant: not found
    assert kitchen_from_sale(a, "00000000-0000-0000-0000-000000000000").status_code == 404


def test_tickets_of_one_tenant_never_show_up_for_another(a, b, app):
    station(app, "t-a", "KOHV", "bar")
    o = set_lines(a, open_order(a), [("KOHV", 1)]).json()
    assert send(a, o).status_code == 201
    assert b.get("/api/v1/kitchen/tickets").json() == []


def test_owner_sets_the_station_on_the_product_card_and_bad_values_are_refused(a, app):
    m = a.as_role("manager", cashier="mari")
    pid = a.product_id("SAI")
    card = m.get(f"/api/v1/catalog/products/{pid}").json()
    assert card["prep_station"] == "kitchen"                             # existing products: as before
    r = m.put(f"/api/v1/catalog/products/{pid}", {"version": card["version"], "prep_station": "none"})
    assert r.status_code == 200, r.text
    assert r.json()["prep_station"] == "none"
    with app.state.session_factory() as s:
        assert s.scalar(select(Product.prep_station).where(Product.id == pid)) is None
    till = next(p for p in a.get("/api/v1/products").json() if p["id"] == pid)
    assert till["prep_station"] is None                                  # the till knows not to send it
    bad = m.put(f"/api/v1/catalog/products/{pid}", {"version": r.json()["version"],
                                                    "prep_station": "garage"})
    assert bad.status_code == 422


def test_a_new_product_made_nowhere_is_stored_without_a_station(a, app):
    """Regression: a plain None let the column default ("kitchen") fill in."""
    m = a.as_role("manager", cashier="mari")
    r = m.post("/api/v1/catalog/products", {"sku": "VESI2", "name": "Vesi pudelis", "base_price_cents": 150,
                                            "tax_category": "standard", "prep_station": "none"})
    assert r.status_code == 201, r.text
    pid = r.json()["product"]["id"]
    with app.state.session_factory() as s:
        assert s.scalar(select(Product.prep_station).where(Product.id == pid)) is None
    r = m.post("/api/v1/catalog/products", {"sku": "BAAR2", "name": "Mojito", "base_price_cents": 800,
                                            "tax_category": "standard", "prep_station": "bar"})
    with app.state.session_factory() as s:
        assert s.scalar(select(Product.prep_station).where(Product.id == r.json()["product"]["id"])) == "bar"


def test_demo_menu_routes_bottled_drinks_and_retail_to_no_station(tmp_path):
    """The seeded demo café: coffee → bar, food → kitchen, bottled drinks / books → counter."""
    from axar_pos.db import init_db, make_engine, seed_demo
    engine = make_engine(f"sqlite:///{tmp_path / 'demo.db'}")
    factory = init_db(engine)
    seed_demo(factory)
    with factory() as s:
        got = dict(s.execute(select(Product.category, Product.prep_station)).all())
    engine.dispose()
    assert got["Kohv"] == "bar" and got["Toit"] == "kitchen"
    assert got["Joogid"] is None and got["Muud"] is None
