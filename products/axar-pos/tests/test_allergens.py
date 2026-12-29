"""What an offer contains is counted from its recipe; goods nobody has checked are named, never shown as free."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from axar_pos.models import AuthEvent, Product
from test_auth import settings, shop, world  # noqa: F401  (fixtures)
from test_office_places import manager_office

KG = 1_000_000
I = "/api/v1/inventory"  # noqa: E741


def ok(r):
    assert r.status_code in (200, 201), r.text
    return r.json()


def goods(a, name, kind="ingredient", uom="kg"):
    return ok(a.post(f"{I}/items", {"name": name, "kind": kind, "uom": uom}))["id"]


def recipe(a, lines, **owner):
    return ok(a.post(f"{I}/recipes", {"valid_from": "2026-01-01", "yield_micro": KG, **owner,
                                      "lines": [{"item_id": i, "qty_micro": KG // 10} for i in lines]}))


def mark(a, item, now, was=None):
    return a.put(f"{I}/items/{item}/allergens", {"was": was, "now": now})


def offer(a, sku="KOHV"):
    x = next(x for x in ok(a.get(f"{I}/allergens"))["products"] if x["sku"] == sku)
    return {c["code"]: c["from"] for c in x["contains"]}, x["unchecked"], x["linked"]


@pytest.fixture
def k(shop):  # noqa: F811
    a = shop["adm"]
    out = {"a": a, "product": next(p["id"] for p in ok(a.get(f"{I}/offers")) if p["sku"] == "KOHV")}
    for key, name in (("flour", "Jahu"), ("butter", "Või"), ("salt", "Sool")):
        out[key] = goods(a, name)
    out["dough"], out["box"] = goods(a, "Tainas", "finished"), goods(a, "Karp", "packaging", "pcs")
    return out


def test_an_offer_contains_what_its_batches_contain(k):
    a = k["a"]
    assert offer(a) == ({}, [], False)                               # nobody said what it is made of
    recipe(a, [k["flour"], k["butter"]], output_item_id=k["dough"])
    recipe(a, [k["dough"], k["butter"], k["salt"], k["box"]], product_id=k["product"])
    assert offer(a) == ({}, ["Jahu", "Sool", "Või"], True)           # the dough is known by its parts, a box is not eaten
    ok(mark(a, k["flour"], ["gluten"]))
    ok(mark(a, k["butter"], ["milk"]))
    assert offer(a) == ({"gluten": ["Jahu"], "milk": ["Või"]}, ["Sool"], True)
    ok(mark(a, k["salt"], []))
    assert offer(a) == ({"gluten": ["Jahu"], "milk": ["Või"]}, [], True)
    ok(mark(a, k["dough"], ["eggs"]))                                # what is said of the dough itself is added
    ok(mark(a, k["salt"], None, was=[]))                             # and a check can be taken back
    assert offer(a) == ({"gluten": ["Jahu"], "eggs": ["Tainas"], "milk": ["Või"]}, ["Sool"], True)
    seen = {g["name"]: g for g in ok(a.get(f"{I}/allergens"))["goods"]}
    assert "Karp" not in seen and seen["Tainas"]["made"] and not seen["Jahu"]["made"]
    assert (seen["Jahu"]["allergens"], seen["Sool"]["allergens"], seen["Jahu"]["used"]) == (["gluten"], None, True)


def test_the_recipe_of_today_counts_and_a_circle_of_batches_ends(k):
    a = k["a"]
    ok(mark(a, k["flour"], ["gluten"]))
    ok(mark(a, k["butter"], ["milk"]))
    recipe(a, [k["flour"]], product_id=k["product"])
    recipe(a, [k["butter"]], product_id=k["product"])                # a new version of the same day
    ok(a.post(f"{I}/recipes", {"product_id": k["product"], "valid_from": "2099-01-01", "yield_micro": KG,
                               "lines": [{"item_id": k["flour"], "qty_micro": KG}]}))
    assert offer(a) == ({"milk": ["Või"]}, [], True)
    sauce = goods(a, "Kaste", "finished")
    recipe(a, [sauce, k["flour"]], output_item_id=k["dough"])
    recipe(a, [k["dough"], k["butter"]], output_item_id=sauce)
    recipe(a, [sauce], product_id=k["product"])
    assert offer(a) == ({"gluten": ["Jahu"], "milk": ["Või"]}, [], True)


def test_goods_sold_as_they_are_and_a_variant_that_follows_its_base(k, world):  # noqa: F811
    a = k["a"]
    bar = goods(a, "Šokolaad", "resale", "pcs")
    ok(a.post(f"{I}/sell-item", {"product_id": k["product"], "item_id": bar}))
    with world.app.state.session_factory() as s:
        base = s.get(Product, k["product"])
        s.add(Product(tenant_id=base.tenant_id, sku="KOHV-V", name="Variant", price_cents=100, tax_category=base.tax_category,
                      category=base.category, variant_of_id=base.id))
        s.commit()
    assert offer(a) == offer(a, "KOHV-V") == ({}, ["Šokolaad"], True)
    ok(mark(a, bar, ["nuts", "milk"]))
    assert offer(a) == offer(a, "KOHV-V") == ({"milk": ["Šokolaad"], "nuts": ["Šokolaad"]}, [], True)


def test_two_people_and_a_repeated_press(k, world):  # noqa: F811
    a, butter = k["a"], k["butter"]
    assert ok(mark(a, butter, ["nuts", "milk", "milk"]))["allergens"] == ["milk", "nuts"]
    assert mark(a, butter, ["milk", "nuts"]).status_code == 200      # the same again: the answer was lost
    assert mark(a, butter, []).status_code == 409                    # the other saw goods nobody had checked
    assert mark(a, butter, ["piim"], was=["milk", "nuts"]).status_code == 422
    assert mark(a, 999_999, []).status_code == 404
    with world.app.state.session_factory() as s:
        rows = [json.loads(x.detail) for x in s.scalars(select(AuthEvent).where(AuthEvent.event == "stock.item_changed"))]
    assert [(r["field"], r["was"], r["now"]) for r in rows] == [("allergens", None, "milk,nuts")]


def test_a_place_manager_reads_and_another_company_sees_nothing(k, shop, world):  # noqa: F811
    m = manager_office(shop, world, shop["manager"])
    ok(mark(k["a"], k["butter"], ["milk"]))
    assert mark(m, k["butter"], [], was=["milk"]).status_code == 403
    assert next(g for g in ok(m.get(f"{I}/allergens"))["goods"] if g["name"] == "Või")["allergens"] == ["milk"]
    b = world.admin(tenant="t-b")
    assert mark(b, k["butter"], [], was=["milk"]).status_code == 404
    assert not [g for g in ok(b.get(f"{I}/allergens"))["goods"] if g["name"] == "Või"]
