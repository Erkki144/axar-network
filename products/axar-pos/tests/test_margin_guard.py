"""The margin guard (owner 27.12): what the ingredients of an offer cost of its price, and which offers cost too much.

Who and how, written down before the code:
- The owner says once how much of the price (without VAT) the ingredients may cost: for everything, for one group
  (drinks are not food) or for one offer. The nearest one counts. Nothing is said = nothing is judged.
- A delivery is dearer: the offer is told at once, not when the old goods are used up. It says which goods, from what
  to what, and the lowest price that keeps the limit. One press proposes it; another person approves it as always.
- "Leave it": the offer gets a limit of its own at what it costs now, so it speaks up again only when it gets worse.
- A price that waits for approval, or is approved for later, is not asked for again.
- Two places: each with its own goods, its own price list. The manager of one place sees only the own place, changes nothing.
- A missing purchase price is said, never counted as zero.

The cost must be the one the recipe page shows. Runs on SQLite and PostgreSQL."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from axar_pos.models import AuthEvent, CostLimit
from test_auth import settings, shop, world  # noqa: F401  (fixtures)
from test_office_places import manager_office
from test_production import kitchen, produce  # noqa: F401  (fixture)

KG = 1_000_000
INV, URL, LIMIT = "/api/v1/inventory", "/api/v1/pricing/margins", "/api/v1/pricing/cost-limits"


def ok(r):
    assert r.status_code in (200, 201), r.text
    return r.json()


@pytest.fixture
def m(kitchen, shop, world):  # noqa: F811
    """Fries: 200 g of potatoes at 5.00 a kilo = 1.00. 5.00 with 24 % VAT is 4.03 without: 24.8 %."""
    out = {**kitchen, "shop": shop, "world": world, "n": 0, "sup": ok(kitchen["adm"].get(f"{INV}/suppliers"))[0]["id"]}
    out["fries"] = offer(out, "Friikartulid", 500, [(kitchen["pot"], 200_000)])
    return out


def offer(m, name, cents, lines=None, **more):
    adm = m["adm"]
    p = ok(adm.post("/api/v1/catalog/products", {"name": name, "base_price_cents": cents, **more}))["product"]["id"]
    approve(m)
    if lines:
        recipe(m, p, lines)
    return p


def recipe(m, product, lines, day="2026-01-01"):
    ok(m["adm"].post(f"{INV}/recipes", {"product_id": product, "valid_from": day,
                                        "lines": [{"item_id": i, "qty_micro": q} for i, q in lines]}))


def approve(m):
    """Four eyes: the other manager."""
    if "second" not in m:
        m["second"] = m["world"].admin(login="teine", password="Teine-Parool-77!", secret=ok(m["adm"].put(
            f"/api/v1/admin/staff/{second(m)}/credentials", {"login": "teine", "password": "Teine-Parool-77!"}))["totp_secret"])
    ids = [x["id"] for x in ok(m["second"].get("/api/v1/pricing/prices/pending"))]
    if ids:
        ok(m["second"].post("/api/v1/pricing/prices/approve", {"version_ids": ids}))


def second(m):
    return ok(m["adm"].post("/api/v1/admin/staff", {"display_name": "Teine Juhataja", "roles": [
        {"role": "manager", "location_id": None}]}))["id"]


def buy(m, item, kilos, net, wh="w1", day="2026-03-10"):
    m["n"] += 1
    d = ok(m["adm"].post(f"{INV}/documents", {
        "supplier_id": m["sup"], "doc_type": "invoice", "doc_no": f"A-{m['n']}", "doc_date": day, "warehouse_id": m[wh],
        "lines": [{"item_id": item, "qty_micro": kilos * KG, "net_cents": net, "vat_rate_bp": 2400}]}))
    ok(m["adm"].post(f"{INV}/documents/{d['id']}/post"))


def limit(m, pct, who=None, status=200, **where):
    r = (who or m["adm"]).put(LIMIT, {"limit_bp": None if pct is None else pct * 100, **where})
    assert r.status_code == status, r.text


def look(m, who=None):
    return ok((who or m["adm"]).get(URL))


def row(m, name, who=None, list_name=None):
    got = [x for x in look(m, who)["rows"] if x["name"] == name and x["price_list"] == list_name]
    assert len(got) == 1, got
    return got[0]


def waits(m, who=None):
    return ok((who or m["adm"]).get("/api/v1/admin/today"))["waiting"]["over_cost"]


def on_the_recipe_page(m, product, who=None):
    lines = ok(m["adm"].get(f"{INV}/recipes?product_id={product}"))["lines"]
    return ok((who or m["adm"]).post(f"{INV}/recipes/preview", {"product_id": product, "lines": [
        {"item_id": x["item_id"], "qty_micro": x["qty_micro"]} for x in lines]}))


def test_nothing_is_judged_until_the_owner_says_how_much(m):
    x = row(m, "Friikartulid")
    page = on_the_recipe_page(m, m["fries"])
    assert (x["price_cents"], x["cost_cents"], x["cost_bp"]) == (500, 100, 2481) == \
        (page["price_gross_cents"], page["cost_per_unit_cents"], page["food_cost_bp"])
    assert (x["limit"], x["over"], x["needed_cents"], look(m)["limit_bp"], waits(m)) == (None, False, None, None, [])


def test_the_limit_and_the_lowest_price_that_keeps_it(m):
    limit(m, 25)
    assert not row(m, "Friikartulid")["over"] and waits(m) == []
    limit(m, 24)
    x = row(m, "Friikartulid")
    # 1.00 / 24 % = 4.17 without VAT = 5.17 with it; the next 10 cents.
    assert x["over"] and x["needed_cents"] == 520 and waits(m) == ["Friikartulid"]
    ok(m["adm"].post("/api/v1/pricing/prices", {"product_id": m["fries"], "price_list_id": None, "price_cents": 520}))
    x = row(m, "Friikartulid")
    assert x["over"] and x["pending"]["price_cents"] == 520 and x["pending"]["enough"] and waits(m) == []
    approve(m)
    x = row(m, "Friikartulid")
    assert not x["over"] and x["pending"] is None and x["price_cents"] == 520


@pytest.mark.parametrize("cost_micro, pct", [(200_000, 24), (199_999, 7), (37_000, 31), (1_000_000, 33), (413_000, 100), (2_000, 1)])
def test_the_needed_price_is_enough_and_ten_cents_less_is_not(m, cost_micro, pct):
    p = offer(m, "Proov", 10, [(m["pot"], cost_micro)])
    limit(m, pct)
    need = row(m, "Proov")["needed_cents"]
    for cents, over in ((need, False), (need - 10, True)):
        ok(m["adm"].post("/api/v1/pricing/prices", {"product_id": p, "price_list_id": None, "price_cents": cents}))
        approve(m)
        assert row(m, "Proov")["over"] is over, (cents, over)


def test_a_dearer_delivery_is_told_before_the_old_goods_are_used_up(m):
    limit(m, 25)
    buy(m, m["pot"], 1, 6_00)                                          # 5.00 -> 6.00; in stock the average is 5.09
    x = row(m, "Friikartulid")
    assert (x["cost_cents"], x["next_cost_cents"], x["over"]) == (102, 120, True)
    assert x["cost_cents"] == on_the_recipe_page(m, m["fries"])["cost_per_unit_cents"]
    why, = x["why"]
    assert (why["name"], why["uom"], why["before_micro"], why["now_micro"], why["doc_no"], why["doc_date"]) == \
        ("Kartul", "kg", 500 * KG, 600 * KG, "A-1", "2026-03-10")
    assert x["needed_cents"] == 600                                    # 1.20 / 25 % = 4.80; with VAT 5.95
    buy(m, m["pot"], 1, 4_00, day="2026-03-11")                                          # cheaper again: what is in stock counts, nothing got dearer
    x = row(m, "Friikartulid")
    assert x["next_cost_cents"] is None and x["why"] == [] and not x["over"]


def test_the_nearest_limit_counts_and_can_be_taken_back(m):
    adm = m["adm"]
    food = ok(adm.post("/api/v1/catalog/groups", {"name": "Toit"}))["id"]
    side = ok(adm.post("/api/v1/catalog/groups", {"name": "Lisandid", "parent_id": food}))["id"]
    offer(m, "Kartulipuder", 500, [(m["pot"], 200_000)], group_id=side)
    limit(m, 30)
    said = lambda: (lambda x: (x["limit"]["bp"], x["limit"]["from"], x["limit"]["name"], x["over"]))(row(m, "Kartulipuder"))  # noqa: E731
    p = row(m, "Kartulipuder")["product_id"]
    assert said() == (3000, "all", None, False)
    limit(m, 20, group_id=food)
    assert said() == (2000, "group", "Toit", True) and not row(m, "Friikartulid")["over"]
    limit(m, 28, group_id=side)
    assert said() == (2800, "group", "Lisandid", False)
    limit(m, 10, product_id=p)
    assert said() == (1000, "product", None, True)
    limit(m, None, product_id=p)
    limit(m, None, group_id=side)
    assert said() == (2000, "group", "Toit", True)
    assert {g["id"]: g["limit_bp"] for g in look(m)["groups"]} == {food: 2000, side: None}
    limit(m, None, group_id=food)
    limit(m, None)
    assert row(m, "Kartulipuder")["limit"] is None
    with m["world"].app.state.session_factory() as s:
        said = [json.loads(e.detail) for e in s.scalars(select(AuthEvent).where(AuthEvent.event == "pricing.cost_limit")
                                                        .order_by(AuthEvent.id))]
    assert len(said) == 8 and said[0] == {"for": "all", "before": None, "after": 3000}
    assert said[-2] == {"for": f"group:{food}", "before": 2000, "after": None}


def test_a_missing_purchase_price_is_said_and_never_counted_as_zero(m):
    limit(m, 1)
    cheese = ok(m["adm"].post(f"{INV}/items", {"name": "Juust", "kind": "ingredient", "uom": "kg"}))["id"]
    offer(m, "Juustukartul", 700, [(m["pot"], 200_000), (cheese, 100_000)])
    offer(m, "Retseptita", 700)
    got = look(m)
    x = row(m, "Juustukartul")
    assert (x["cost_cents"], x["cost_bp"], x["over"], x["needed_cents"], x["no_price"]) == (None, None, False, None, ["Juust"])
    assert "Retseptita" in got["no_recipe"] and "Retseptita" not in [r["name"] for r in got["rows"]]
    assert "Juustukartul" not in waits(m)
    buy(m, cheese, 1, 9_00)
    assert row(m, "Juustukartul")["cost_cents"] == 190 and "Juustukartul" in waits(m)


def test_what_the_kitchen_makes_gets_dearer_with_its_ingredients(m):
    produce(m["adm"], m)                                               # soup: 200 g of potatoes, 1.00 a portion
    p = offer(m, "Päevasupp", 400)
    ok(m["adm"].post(f"{INV}/sell-item", {"product_id": p, "item_id": m["soup"]}))
    assert row(m, "Päevasupp")["cost_cents"] == 100
    buy(m, m["pot"], 1, 10_00)
    x = row(m, "Päevasupp")
    assert (x["cost_cents"], x["next_cost_cents"]) == (100, 200) and [w["name"] for w in x["why"]] == ["Kartul"]


def card(m, p):
    r = ok(m["adm"].get(f"/api/v1/catalog/products/{p}"))
    return r.get("product", r)


def test_two_places_with_their_own_goods_and_their_own_price(m, shop):  # noqa: F811
    adm = m["adm"]
    limit(m, 30)
    buy(m, m["pot"], 10, 100_00, wh="w2")                              # the harbour pays twice as much
    x = row(m, "Friikartulid")
    assert (x["cost_cents"], x["place"], x["over"]) == (200, "Sadama kohvik", True)
    here = next(p for p in ok(adm.get("/api/v1/pricing/outlets")) if p["name"] == "Sadama kohvik")
    dear = ok(adm.post("/api/v1/pricing/lists", {"name": "Sadam"}))["id"]
    ok(adm.put(f"/api/v1/pricing/outlets/{here['id']}", {"price_list_id": dear}))
    assert row(m, "Friikartulid")["cost_cents"] == 200                  # the list says nothing about it: still the base price
    ok(adm.post("/api/v1/pricing/prices", {"product_id": m["fries"], "price_list_id": dear, "price_cents": 700}))
    approve(m)
    home, harbour = row(m, "Friikartulid"), row(m, "Friikartulid", list_name="Sadam")
    assert (home["cost_cents"], home["over"], harbour["cost_cents"], harbour["price_cents"], harbour["over"]) == (100, False, 200, 700, True)
    assert harbour["price_list_id"] == dear and harbour["needed_cents"] == 830
    ok(adm.post("/api/v1/pricing/prices", {"product_id": m["fries"], "price_list_id": dear, "price_cents": None}))
    approve(m)
    row(m, "Friikartulid")                                              # not sold there any more: one row again


def test_a_place_that_keeps_none_of_the_goods_is_not_judged_by_the_others(m, shop):  # noqa: F811
    """A new place without goods took the dearest cost of the others and made every price look too low."""
    limit(m, 30)
    empty = next(p for p in ok(m["adm"].get("/api/v1/pricing/outlets")) if p["name"] not in ("Sadama kohvik",) and p["id"] != shop["loc"])
    buy(m, m["pot"], 10, 100_00, wh="w2")
    lists = {}
    for name in ("Sadama kohvik", empty["name"]):
        where = next(p for p in ok(m["adm"].get("/api/v1/pricing/outlets")) if p["name"] == name)
        lists[name] = ok(m["adm"].post("/api/v1/pricing/lists", {"name": f"Kiri {name}"}))["id"]
        ok(m["adm"].put(f"/api/v1/pricing/outlets/{where['id']}", {"price_list_id": lists[name]}))
    ok(m["adm"].post("/api/v1/pricing/prices", {"product_id": m["fries"], "price_list_id": lists["Sadama kohvik"], "price_cents": 1000}))
    approve(m)
    x = row(m, "Friikartulid")                                          # sold at home and in the empty place
    assert (x["cost_cents"], x["over"], x["place"] != empty["name"]) == (100, False, True)


def test_the_manager_of_one_place_sees_the_own_place_and_changes_nothing(m, shop, world):  # noqa: F811
    limit(m, 30)
    buy(m, m["pot"], 10, 7_7731, wh="w2")
    boss = manager_office(shop, world, shop["manager"])                 # of L1
    got = look(m, boss)
    x = row(m, "Friikartulid", boss)
    assert (x["cost_cents"], x["next_cost_cents"], x["over"], x["why"], got["can_change"]) == (100, None, False, [], False)
    assert "Sadama kohvik" not in json.dumps(got, ensure_ascii=False) and waits(m, boss) == []
    assert x["cost_cents"] == on_the_recipe_page(m, m["fries"], boss)["cost_per_unit_cents"]
    # Goods only the other place keeps: the price paid there is not told here, not even as "the dearest of all".
    fish = ok(m["adm"].post("/api/v1/inventory/items", {"name": "Lõhe", "kind": "ingredient", "uom": "kg"}))["id"]
    offer(m, "Lõheleib", 700, [(fish, 100_000)])
    approve(m)
    buy(m, fish, 1, 33_33, wh="w2")
    assert row(m, "Lõheleib")["cost_cents"] == 333                       # the whole company sees it
    x = row(m, "Lõheleib", boss)
    assert (x["cost_cents"], x["next_cost_cents"], x["why"], [n for n in x["no_price"]]) == (None, None, [], ["Lõhe"])
    # Goods that came from the other place: here they cost what they came with. The other place's next, dearer purchase
    # and its document are the whole company's to see.
    ok(m["adm"].post(f"{INV}/transfers", {"from_warehouse_id": m["w2"], "to_warehouse_id": m["w1"],
                                                "lines": [{"item_id": fish, "qty_micro": KG // 2}]}, {"Idempotency-Key": "fish-to-l1"}))
    buy(m, fish, 1, 55_55, wh="w2", day="2026-03-11")
    x = row(m, "Lõheleib", boss)
    assert (x["cost_cents"], x["next_cost_cents"], x["why"]) == (333, None, [])
    x = row(m, "Lõheleib")
    assert x["next_cost_cents"] == 556 and x["why"][0]["name"] == "Lõhe"
    limit(m, 50, boss, 403)
    limit(m, 50, boss, 403, product_id=m["fries"])
    assert look(m)["limit_bp"] == 3000 and look(m)["can_change"]


def test_only_what_is_sold_is_looked_at(m):
    adm = m["adm"]
    limit(m, 1)
    base = offer(m, "Latte", 400, [(m["pot"], 100_000)])
    ok(adm.post(f"/api/v1/catalog/products/{base}/variants", {"label": "kaerapiim", "base_price_cents": 450}))
    names = lambda: {x["name"] for x in look(m)["rows"]}  # noqa: E731
    assert "Latte" in names()                                           # the variant has no approved price yet
    approve(m)
    variant = next(n for n in names() if "kaerapiim" in n)
    assert "Latte" not in names() and row(m, variant)["cost_cents"] == 50  # follows the recipe of its base
    for field in ({"active": False}, {"hidden_at_till": True}):
        p = offer(m, "Ära müü", 400, [(m["pot"], 100_000)])
        assert "Ära müü" in names()
        ok(adm.put(f"/api/v1/catalog/products/{p}", {"version": card(m, p)["version"], **field, "name": f"Peidus {field}"}))
        assert not [n for n in names() if "Peidus" in n or n == "Ära müü"]
    offer(m, "Tasuta vesi", 0, [(m["pot"], 1_000)])
    x = row(m, "Tasuta vesi")
    assert (x["cost_bp"], x["over"]) == (None, False)                   # free on purpose: there is no share of nothing


def test_a_price_approved_for_later_is_told_and_not_asked_for_again(m, world):  # noqa: F811
    limit(m, 24)
    at = world.clock() + timedelta(days=2)
    ok(m["adm"].post("/api/v1/pricing/prices", {"product_id": m["fries"], "price_list_id": None, "price_cents": 520,
                                                "valid_from": at.isoformat()}))
    approve(m)
    x = row(m, "Friikartulid")
    assert x["over"] and x["coming"]["price_cents"] == 520 and x["coming"]["enough"] and waits(m) == []
    limit(m, 10)                                                        # that price is too low for this limit
    assert not row(m, "Friikartulid")["coming"]["enough"] and waits(m) == ["Friikartulid"]


@pytest.mark.parametrize("body, status", [({"limit_bp": 0}, 422), ({"limit_bp": -1}, 422), ({"limit_bp": 100_001}, 422),
                                          ({"limit_bp": 3000, "group_id": 1, "product_id": 1}, 422), ({}, 422), ({"limit_bp": "30"}, 422),
                                          ({"limit_bp": 3000, "product_id": 999_999}, 404), ({"limit_bp": 3000, "group_id": 999_999}, 404)])
def test_a_wrong_limit_is_refused_and_nothing_is_kept(m, body, status):
    assert m["adm"].put(LIMIT, body).status_code == status
    with m["world"].app.state.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(CostLimit)) == 0


def test_another_company_sees_and_changes_nothing(m, world):  # noqa: F811
    limit(m, 24)
    limit(m, 10, product_id=m["fries"])
    b = world.admin(tenant="t-b")
    got = look(m, b)
    assert got["limit_bp"] is None and "Friikartulid" not in json.dumps(got, ensure_ascii=False)
    limit(m, 50, b, 404, product_id=m["fries"])
    limit(m, 50, b)
    assert look(m)["limit_bp"] == 2400
    assert m["shop"]["till"].get(URL).status_code in (401, 403)


def test_two_people_say_the_first_limit_at_the_same_moment(m):
    """One row for one thing, whoever comes first; nobody gets an error."""
    m["second"].get(URL)
    with ThreadPoolExecutor(4) as pool:
        got = list(pool.map(lambda i: (m["adm"], m["second"])[i % 2].put(LIMIT, {"limit_bp": 2000 + i}).status_code, range(8)))
    assert got == [200] * 8
    with m["world"].app.state.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(CostLimit)) == 1


def test_the_price_that_is_enough_is_the_lowest_one_by_trying_them_all():
    """The rule written the plain way (net = price / 1.24, the VAT rounded to a cent), without the module's own arithmetic."""
    from fractions import Fraction

    from axar_pos.margin_guard import needed_price

    def enough(cost, gross, rate, bp):
        vat = int(Fraction(gross * rate, 10_000 + rate) + Fraction(1, 2))
        return Fraction(cost, gross - vat) <= Fraction(bp, 10_000) if gross > vat else False

    for rate in (2400, 1300, 900, 0):
        for bp in (100, 1900, 3000, 3333, 10_000):
            for cost in (*range(1, 60), 80, 99, 100, 101, 333, 1234):
                got = needed_price(cost, rate, bp)
                assert got == next(g for g in range(10, 200_000, 10) if g + 40 >= got and enough(cost, g, rate, bp)), (cost, rate, bp)
                assert got <= 10 or not enough(cost, got - 10, rate, bp)


def test_a_cost_exactly_at_the_limit_is_within_it(m):
    p = offer(m, "Täpselt", 1240, [(m["pot"], 600_000)])                 # 3.00 of 10.00 without VAT
    limit(m, 30, product_id=p)
    x = row(m, "Täpselt")
    assert (x["cost_bp"], x["over"], x["needed_cents"]) == (3000, False, None)
