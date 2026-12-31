"""Where goods are used: every recipe with its quantity, and one change for all of them when the goods change."""

import os
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import func, select

from axar_pos.models import AuthEvent, Recipe
from test_auth import settings, shop, world  # noqa: F401  (fixtures)
from test_production import KG, kitchen  # noqa: F401  (fixture)

INV = "/api/v1/inventory"


@pytest.fixture
def u(kitchen, world):  # noqa: F811
    """Potatoes: 2 offers and the soup made in batches. Onions are in one of the offers too."""
    adm = kitchen["adm"]
    new = lambda name, uom="kg": adm.post(f"{INV}/items", {"name": name, "kind": "ingredient", "uom": uom}).json()["id"]  # noqa: E731
    onion, sweet, box = new("Sibul"), new("Bataat"), new("Karp", "pcs")
    for sku, name in (("PRAAD", "Praad"), ("VORM", "Vormiroog")):
        r = adm.post("/api/v1/catalog/products", {"sku": sku, "name": name, "base_price_cents": 900})
        assert r.status_code == 201, r.text
    offers = {x["name"]: x for x in adm.get(f"{INV}/offers").json()}
    a, b = offers["Praad"], offers["Vormiroog"]
    out = {**kitchen, "onion": onion, "sweet": sweet, "box": box, "a": a, "b": b, "world": world}
    save(out, a, [(kitchen["pot"], 200_000), (onion, 50_000)])
    save(out, b, [(kitchen["pot"], 300_000)])
    return out


def save(u, offer, lines, day="2026-03-01", status=201):
    r = u["adm"].post(f"{INV}/recipes", {"product_id": offer["id"], "valid_from": day,
                                         "lines": [{"item_id": i, "qty_micro": q} for i, q in lines]})
    assert r.status_code == status, r.text
    return r.json()


def used(u, item="pot"):
    r = u["adm"].get(f"{INV}/items/{u[item]}/used-in")
    assert r.status_code == 200, r.text
    return r.json()


def change(u, lines, item="pot"):
    return u["adm"].post(f"{INV}/items/{u[item]}/used-in", {"lines": lines})


def swap(x, new, qty=None):
    return {"recipe_id": x["recipe_id"], "item_id": new, "qty_micro": qty or x["qty_micro"]}


def recipe(u, offer):
    return {x["item_id"]: x["qty_micro"] for x in u["adm"].get(f"{INV}/recipes?product_id={offer['id']}").json()["lines"]}


def versions(u):
    with u["world"].app.state.session_factory() as s:
        return s.scalar(select(func.count()).select_from(Recipe))


def test_every_recipe_with_its_quantity(u):
    got = used(u)
    assert {(x["name"], x["qty_micro"], x["yield_micro"] if x["output_item_id"] else None, x["in_use"]) for x in got["recipes"]} \
        >= {(u["a"]["name"], 200_000, None, True), (u["b"]["name"], 300_000, None, True)}
    soup, = [x for x in got["recipes"] if x["output_item_id"] == u["soup"]]
    assert soup["yield_micro"] > 0 and len(got["recipes"]) == 3 and got["offers"] == []
    first, = [x for x in got["recipes"] if x["product_id"] == u["a"]["id"]]
    assert first["others"] == [{"item_id": u["onion"], "qty_micro": 50_000}]
    assert used(u, "sweet") == {"item_id": u["sweet"], "recipes": [], "offers": [], "sold_as": []}


def test_an_older_version_is_not_a_use_and_a_later_one_is(u):
    save(u, u["b"], [(u["onion"], KG)])                                # b has no potatoes any more
    assert u["b"]["id"] not in {x["product_id"] for x in used(u)["recipes"]}
    save(u, u["b"], [(u["pot"], 400_000)], day="2099-01-01")           # but will have them again
    later, = [x for x in used(u)["recipes"] if x["product_id"] == u["b"]["id"]]
    assert (later["valid_from"], later["later"], later["qty_micro"]) == ("2099-01-01", True, 400_000)
    assert change(u, [swap(later, u["sweet"])]).status_code == 200
    assert recipe(u, u["b"]) == {u["onion"]: KG}                       # what holds today is as it was
    assert [(x["valid_from"], x["qty_micro"]) for x in used(u, "sweet")["recipes"]] == [("2099-01-01", 400_000)]
    assert u["b"]["id"] not in {x["product_id"] for x in used(u)["recipes"]}


def test_the_goods_change_in_all_recipes_at_once(u):
    r = change(u, [swap(x, u["sweet"]) for x in used(u)["recipes"]])
    assert r.status_code == 200 and r.json()["changed"] == 3
    assert used(u)["recipes"] == [] and len(used(u, "sweet")["recipes"]) == 3
    assert recipe(u, u["a"]) == {u["sweet"]: 200_000, u["onion"]: 50_000}
    with u["world"].app.state.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(AuthEvent).where(AuthEvent.event == "stock.recipe_goods_changed")) == 3
    assert u["adm"].put(f"{INV}/items/{u['onion']}/in-use", {"active": False}).status_code == 409


def test_only_the_quantity_or_only_one_recipe(u):
    a, = [x for x in used(u)["recipes"] if x["product_id"] == u["a"]["id"]]
    assert change(u, [swap(a, u["pot"], 250_000)]).json()["changed"] == 1
    assert recipe(u, u["a"]) == {u["pot"]: 250_000, u["onion"]: 50_000} and recipe(u, u["b"]) == {u["pot"]: 300_000}
    before = versions(u)
    a, = [x for x in used(u)["recipes"] if x["product_id"] == u["a"]["id"]]
    assert change(u, [swap(a, u["pot"])]).json()["changed"] == 0 and versions(u) == before        # the same: no new version


def test_goods_that_are_in_the_recipe_already_are_added_together(u):
    a, = [x for x in used(u)["recipes"] if x["product_id"] == u["a"]["id"]]
    assert change(u, [swap(a, u["onion"])]).status_code == 200
    assert recipe(u, u["a"]) == {u["onion"]: 250_000}
    save(u, u["b"], [(u["onion"], 50_000), (u["pot"], 200_000)])       # the same, whichever stands first
    b, = [x for x in used(u)["recipes"] if x["product_id"] == u["b"]["id"]]
    assert change(u, [swap(b, u["onion"])]).status_code == 200
    assert recipe(u, u["b"]) == {u["onion"]: 250_000}


def test_goods_written_on_two_lines_are_swapped_once(u):
    save(u, u["a"], [(u["pot"], 200_000), (u["onion"], 50_000), (u["pot"], 100_000)])
    a, = [x for x in used(u)["recipes"] if x["product_id"] == u["a"]["id"]]
    assert a["qty_micro"] == 300_000
    assert change(u, [swap(a, u["sweet"])]).status_code == 200
    assert recipe(u, u["a"]) == {u["sweet"]: 300_000, u["onion"]: 50_000}


def test_one_refusal_changes_nothing(u):
    rows, before = used(u)["recipes"], versions(u)
    soup, = [x for x in rows if x["output_item_id"]]
    others = [swap(x, u["sweet"]) for x in rows if x is not soup]
    assert change(u, others + [swap(soup, u["soup"])]).status_code == 422       # the soup out of itself
    u["adm"].put(f"{INV}/items/{u['box']}/in-use", {"active": False})
    assert change(u, others + [swap(soup, u["box"])]).status_code == 409
    assert change(u, others + [swap(soup, 999)]).status_code == 404
    assert change(u, others + others).status_code == 422
    b, = [x for x in rows if x["product_id"] == u["b"]["id"]]
    assert change(u, [swap(b, u["sweet"])], item="onion").status_code == 409     # there are no onions in it
    assert versions(u) == before and len(used(u)["recipes"]) == 3


def test_a_recipe_changed_meanwhile_is_not_overwritten(u):
    rows = used(u)["recipes"]
    save(u, u["b"], [(u["pot"], 350_000)])
    r = change(u, [swap(x, u["sweet"]) for x in rows])
    assert r.status_code == 409 and "meanwhile" in r.json()["message"]
    assert recipe(u, u["b"]) == {u["pot"]: 350_000} and used(u, "sweet")["recipes"] == []


def test_a_recipe_the_sales_do_not_follow_is_shown_but_not_switched_on(u):
    bottle = u["adm"].post(f"{INV}/items", {"name": "Pudel", "kind": "resale", "uom": "pcs"}).json()["id"]
    assert u["adm"].post(f"{INV}/sell-item", {"product_id": u["b"]["id"], "item_id": bottle}).status_code == 200
    b, = [x for x in used(u)["recipes"] if x["product_id"] == u["b"]["id"]]
    assert b["in_use"] is False
    assert change(u, [swap(b, u["sweet"])]).status_code == 409
    assert u["adm"].get(f"{INV}/items/{bottle}/used-in").json()["sold_as"] == [{"product_id": u["b"]["id"], "name": u["b"]["name"]}]


def test_goods_of_nobody_are_not_found(u):
    assert u["adm"].get(f"{INV}/items/999/used-in").status_code == 404
    assert u["adm"].post(f"{INV}/items/999/used-in", {"lines": [{"recipe_id": 1, "item_id": 1, "qty_micro": 1}]}).status_code == 404


def cost(u, lines, item="pot", who="adm"):
    r = u[who].post(f"{INV}/items/{u[item]}/used-in/preview", {"lines": lines})
    assert r.status_code == 200, r.text
    return {x["recipe_id"]: x for x in r.json()}


def buy(u, item, qty, net, warehouse="w1"):
    adm = u["adm"]
    d = adm.post(f"{INV}/documents", {
        "supplier_id": adm.get(f"{INV}/suppliers").json()[0]["id"], "doc_type": "delivery_note", "doc_no": f"H-{item}-{warehouse}",
        "doc_date": "2026-03-10", "warehouse_id": u[warehouse], "freight_cents": 0, "matches_document_id": None,
        "lines": [{"item_id": item, "qty_micro": qty, "net_cents": net, "vat_rate_bp": 2400}]}).json()
    assert adm.post(f"{INV}/documents/{d['id']}/post").status_code == 200


def test_the_cost_shown_before_is_the_cost_of_the_recipe_after(u):
    buy(u, u["onion"], 10 * KG, 2000)
    rows = used(u)["recipes"]
    a, = [x for x in rows if x["product_id"] == u["a"]["id"]]
    got = cost(u, [swap(x, u["sweet"]) for x in rows])
    assert got[a["recipe_id"]]["then"] == {"no_price": ["Bataat"], "cost_cents": None, "food_cost_bp": None}     # not a sum too small
    buy(u, u["sweet"], 10 * KG, 8000)                                 # 8 euros a kilo, the potatoes 5
    lines, before = [swap(x, u["sweet"]) for x in rows], versions(u)
    got = cost(u, lines)

    def page(x):                                                       # what the page of the recipe itself says
        q = f"product_id={x['product_id']}" if x["product_id"] else f"output_item_id={x['output_item_id']}"
        r = u["adm"].get(f"{INV}/recipes?{q}").json()
        c = u["adm"].post(f"{INV}/recipes/preview", {"product_id": r["product_id"], "yield_micro": r["yield_micro"], "lines": r["lines"]}).json()
        return c["cost_per_unit_cents"], c.get("food_cost_bp")
    now = {x["recipe_id"]: page(x) for x in rows}
    assert versions(u) == before                                       # looking saves nothing
    assert change(u, lines).status_code == 200
    for x in rows:
        c = got[x["recipe_id"]]
        assert (c["now"]["cost_cents"], c["now"]["food_cost_bp"]) == now[x["recipe_id"]]
        assert (c["then"]["cost_cents"], c["then"]["food_cost_bp"]) == page(x)
    assert got[a["recipe_id"]]["then"]["cost_cents"] == 170            # 0.2 kg x 8 euros and 50 g x 2 euros
    assert got[a["recipe_id"]]["now"]["cost_cents"] == 110


def test_the_cost_of_a_recipe_changed_meanwhile_is_not_guessed(u):
    rows = used(u)["recipes"]
    save(u, u["b"], [(u["pot"], 350_000)])
    r = u["adm"].post(f"{INV}/items/{u['pot']}/used-in/preview", {"lines": [swap(x, u["sweet"]) for x in rows]})
    assert r.status_code == 409


@pytest.mark.skipif(not os.environ.get("AXAR_TEST_PG"), reason="needs PostgreSQL")
def test_two_people_at_the_same_moment(u):
    rows = used(u)["recipes"]
    with ThreadPoolExecutor(4) as pool:
        got = sorted(r.status_code for r in pool.map(
            lambda n: change(u, [swap(x, u["sweet"]) for x in (rows if n % 2 else rows[::-1])]), range(4)))
    assert got == [200, 409, 409, 409] and len(used(u, "sweet")["recipes"]) == 3
