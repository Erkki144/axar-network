"""Saved Office preview: use the same price and warehouse as POS, without writes."""
from sqlalchemy import func, select

from axar_pos.models import OutboxEvent
from test_catalog_pricing import approve, mgr, new_product, outlet_id, propose, till, two_outlets  # noqa: F401
from test_sold_out_open_price import add_open_product, mark


def preview(client, product_id):
    return client.get(f"/api/v1/catalog/products/{product_id}/readiness")


def test_readiness_matches_signed_off_price_and_physical_stock_config(a, two_outlets):
    team = mgr(a, "office")
    location_a, location_b = outlet_id(a, "L1"), outlet_id(a, "L2")
    wh = team.post("/api/v1/inventory/warehouses",
                   {"location_id": location_a, "code": "TEST", "name": "Köögiladu", "is_default": True})
    assert wh.status_code == 201, wh.text
    p = new_product(a, stock_mode="recipe", prep_station="bar")
    pid = p["product"]["id"]
    assert approve(a, p["price_draft"]["id"]).status_code == 200
    lst = team.post("/api/v1/pricing/lists", {"name": "Sadamahinnad"}).json()["id"]
    assert team.put(f"/api/v1/pricing/outlets/{location_b}", {"price_list_id": lst}).status_code == 200
    assert approve(a, propose(a, pid, 690, price_list_id=lst)["id"]).status_code == 200
    propose(a, pid, 750)  # pending must not appear
    assert mark(a, p["product"]["sku"], True).status_code == 200

    with two_outlets.state.session_factory() as s:
        before = s.scalar(select(func.count()).select_from(OutboxEvent))
    data = preview(team, pid).json()
    with two_outlets.state.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(OutboxEvent)) == before

    x = {o["location_id"]: o for o in data["outlets"]}
    assert data["prep_station"] == "bar" and data["recipe_configured"] is False
    assert x[location_a]["price_cents"] == till(a, "R1")["SELJ"]["price_cents"] == 650
    assert x[location_a]["sold_out"] is True and x[location_a]["till_visible"] is True
    assert x[location_a]["warehouse"] == {"id": wh.json()["id"], "name": "Köögiladu"}
    assert x[location_b]["price_cents"] == till(a, "R3")["SELJ"]["price_cents"] == 690
    assert x[location_b]["sold_out"] is False and x[location_b]["warehouse"] is None
    assert len(x[location_b]["registers"]) == 1

    assert approve(a, propose(a, pid, None, price_list_id=lst)["id"]).status_code == 200
    other = next(o for o in preview(team, pid).json()["outlets"] if o["location_id"] == location_b)
    assert other["price_cents"] is None and other["price_source"] == "list" and not other["till_visible"]
    assert "SELJ" not in till(a, "R3")


def test_open_price_with_no_stock_movement_is_not_a_missing_price(a, app):
    p = add_open_product(app)
    data = preview(mgr(a, "office"), p).json()
    assert data["stock_mode"] == "none"
    assert all(o["price_source"] == "open" and o["price_cents"] is None and o["till_visible"]
               and o["warehouse"] is None for o in data["outlets"])

