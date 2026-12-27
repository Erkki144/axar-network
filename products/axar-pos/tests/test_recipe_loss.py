"""An ingredient's loss: the person writes what goes into the food, the server counts what is taken from stock."""

from __future__ import annotations

import random

import pytest

from axar_pos import inventory
from test_auth import settings, shop, world  # noqa: F401  (fixtures)
from test_allergens import I, KG, goods, ok


def test_what_was_written_comes_back_exactly():
    r = random.Random(75)
    for _ in range(20_000):
        clean, loss = r.randint(1, 10 ** r.randint(1, 13)), r.randint(0, 9000)
        taken = inventory.with_loss(clean, loss)
        assert taken >= clean and inventory.clean_qty(taken, loss) == clean, (clean, loss)


@pytest.fixture
def k(shop):  # noqa: F811
    a = shop["adm"]
    product = next(p["id"] for p in ok(a.get(f"{I}/offers")) if p["sku"] == "KOHV")
    return {"a": a, "product": product, "potato": goods(a, "Kartul"), "salt": goods(a, "Sool")}


def save(k, lines, **owner):
    return k["a"].post(f"{I}/recipes", {"product_id": k["product"], "valid_from": "2026-01-01", **owner, "lines": lines})


def lines(k):
    return [(x["item_id"], x["clean_micro"], x["loss_bp"], x["qty_micro"])
            for x in ok(k["a"].get(f"{I}/recipes?product_id={k['product']}"))["lines"]]


def test_stock_gives_more_than_the_food_gets(k):
    want = [{"item_id": k["potato"], "clean_micro": 200_000, "loss_bp": 2000}, {"item_id": k["salt"], "qty_micro": 5_000}]
    ok(save(k, want))
    assert lines(k) == [(k["potato"], 200_000, 2000, 250_000), (k["salt"], 5_000, 0, 5_000)]
    read = ok(k["a"].get(f"{I}/recipes?product_id={k['product']}"))["lines"]
    ok(save(k, read))                                                       # what is read can be sent back as it is
    assert ok(k["a"].get(f"{I}/recipes?product_id={k['product']}"))["lines"] == read
    seen = ok(k["a"].post(f"{I}/recipes/preview", {"product_id": k["product"], "lines": want}))
    assert [x["qty_micro"] for x in seen["lines"]] == [250_000, 5_000]       # the cost is counted from the same quantity
    use = ok(k["a"].get(f"{I}/items/{k['potato']}/used-in"))["recipes"]
    assert [(x["qty_micro"], x["loss_bp"]) for x in use] == [(250_000, 2000)]


@pytest.mark.parametrize("line", [{"qty_micro": 200, "clean_micro": 200, "loss_bp": 2000}, {}, {"clean_micro": 1, "loss_bp": 9001},
                                  {"clean_micro": 1, "loss_bp": -1}, {"clean_micro": 10**15, "loss_bp": 9000}])
def test_an_unclear_or_impossible_quantity_is_refused(k, line):
    assert save(k, [{"item_id": k["salt"], **line}]).status_code == 422


def test_other_ways_to_change_a_recipe_keep_the_loss_of_goods_that_stay(k):
    a = k["a"]
    ok(save(k, [{"item_id": k["potato"], "clean_micro": 200_000, "loss_bp": 2000},
                {"item_id": k["salt"], "clean_micro": 9_000, "loss_bp": 1000}]))
    sea = goods(a, "Meresool")
    r = ok(a.get(f"{I}/items/{k['salt']}/used-in"))["recipes"][0]
    ok(a.post(f"{I}/items/{k['salt']}/used-in", {"lines": [{"recipe_id": r["recipe_id"], "item_id": sea, "qty_micro": 10_000}]}))
    assert lines(k) == [(k["potato"], 200_000, 2000, 250_000), (sea, 10_000, 0, 10_000)]      # the loss of salt is not sea salt's

    text = a.get(f"{I}/recipes/export").text
    assert "250" in text
    same = ok(a.post(f"{I}/recipes/import/preview", {"text": text}))
    assert same["counts"].get("change", 0) == 0
    changed = text.replace("0,01;kg", "0,02;kg").replace(";10;g", ";20;g")
    assert changed != text
    plan = ok(a.post(f"{I}/recipes/import/preview", {"text": changed}))
    ok(a.post(f"{I}/recipes/import", {"text": changed, "hash": plan["hash"]}))
    assert lines(k) == [(k["potato"], 200_000, 2000, 250_000), (sea, 20_000, 0, 20_000)]
