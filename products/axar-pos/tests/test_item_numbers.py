"""New goods get their number from the server when the person gives none (owner 25.12)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from test_inventory import inv  # noqa: F401  (fixture)


def add(m, name, **kw):
    return m.post("/api/v1/inventory/items", {"name": name, "kind": "ingredient", "uom": "kg", **kw})


def test_goods_without_a_number_get_the_next_free_one(inv):  # noqa: F811
    m = inv["m"]
    assert m.post("/api/v1/catalog/products", {"sku": "1001", "name": "Tee", "base_price_cents": 100}).status_code == 201
    assert add(m, "Sool").json()["sku"] == "1002"                                  # shared with the products
    assert add(m, "Suhkur").json()["sku"] == "1003"
    again = add(m, "  SOOL ")
    assert again.status_code == 409 and "exist already: 1002" in again.json()["message"]
    assert add(m, "Sool", sku="SOOL-2").status_code == 201                         # a number of one's own: meant so
    assert add(m, "Muu", sku="").status_code == 422


def test_two_people_adding_at_once_get_different_numbers_and_one_of_the_same(inv):  # noqa: F811
    m = inv["m"]
    with ThreadPoolExecutor(6) as pool:
        got = list(pool.map(lambda n: add(m, n), ["A1", "A2", "A3", "Sama", "Sama", "Sama"]))
    ok = [r.json()["sku"] for r in got if r.status_code == 201]
    assert len(ok) == 4 == len(set(ok)) and sorted(r.status_code for r in got) == [201] * 4 + [409] * 2
