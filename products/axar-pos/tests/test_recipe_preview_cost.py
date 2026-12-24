"""F71: the recipe's cost preview uses the cost of the warehouse sales take from, not of any warehouse."""
from axar_pos.models import Location
from test_inventory import KG, deliver, inv  # noqa: F401 - fixture


def warehouse(inv, code, loc, default=False):  # noqa: F811
    r = inv["m"].post("/api/v1/inventory/warehouses", {"location_id": loc, "code": code, "name": code, "is_default": default})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def home(inv):  # noqa: F811
    return next(w["location_id"] for w in inv["m"].get("/api/v1/inventory/warehouses").json() if w["id"] == inv["wh"])


def into(inv, wh, doc_no, euros_a_kg):  # noqa: F811
    deliver({**inv, "wh": wh}, doc_no=doc_no, qty=10 * KG, net=euros_a_kg * 1000)


def portion(inv):  # noqa: F811
    r = inv["m"].post("/api/v1/inventory/recipes/preview",
                      {"product_id": inv["supp"], "lines": [{"item_id": inv["potato"], "qty_micro": 200_000}]})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["margin_cents"] == d["price_net_cents"] - d["cost_per_unit_cents"]
    return d["cost_per_unit_cents"], d["lines"][0]["no_cost_yet"]


def test_the_cost_is_that_of_the_warehouse_sales_take_from(inv):  # noqa: F811
    cold = warehouse(inv, "KYLM", home(inv))
    into(inv, inv["wh"], "A", 5)
    into(inv, cold, "B", 9)
    assert portion(inv) == (100, False)                    # 0.2 kg x 5 euros: sales take from the first one
    assert inv["m"].put(f"/api/v1/inventory/warehouses/{cold}", {"is_default": True}).status_code == 200
    assert portion(inv) == (180, False)                    # now they take from the cold store


def test_of_two_places_the_dearer_one_counts_so_the_margin_is_not_overstated(inv):  # noqa: F811
    with inv["app"].state.session_factory() as s:
        two = Location(tenant_id="t-a", code="KAKS", name="Kaks")
        s.add(two)
        s.commit()
        loc = two.id
    into(inv, inv["wh"], "A", 5)
    into(inv, warehouse(inv, "KAKS", loc, default=True), "B", 7)
    into(inv, warehouse(inv, "TAGA", loc), "C", 20)        # a back store never sold from
    assert portion(inv) == (140, False)


def test_goods_only_in_a_back_store_still_have_a_cost(inv):  # noqa: F811
    assert portion(inv) == (0, True)
    into(inv, warehouse(inv, "TAGA", home(inv)), "A", 6)
    assert portion(inv) == (120, False)
