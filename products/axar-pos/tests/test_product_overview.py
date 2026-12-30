"""The product card's figures (owner 30.12), and the two things done from the card: a discount and a quick count.

Who and how, written down before the code:
- The owner opens a product and sees without another press what it earns, what is left, how it sold in seven days and
  which discounts it has. The figures are those of the margin page, the stock page and the sales report, never others.
- The manager of one place sees the own place's money, suppliers and minimums; quantities of every place.
- A quick count is a count like any other: booked at once, in the history, the own warehouse only, twice pressed = once.
- A discount is put on this product or taken off without touching what others do to the same discount.

Runs on SQLite and PostgreSQL."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from sqlalchemy import select

from axar_pos.models import StockCount
from test_auth import open_drawer, settings, shop, world  # noqa: F401  (fixtures)
from test_margin_guard import INV, KG, buy, m, offer, ok, row  # noqa: F401  (fixture)
from test_office_places import manager_office
from test_production import kitchen  # noqa: F401  (fixture)

CAT = "/api/v1/catalog"


def card(m, product, who=None):
    return ok((who or m["adm"]).get(f"{CAT}/products/{product}/overview"))


def house(m, product, wh, who=None):
    goods, = card(m, product, who)["stock"]
    return next(x for x in goods["warehouses"] if x["warehouse_id"] == m[wh])


def test_the_figures_are_those_of_the_other_pages(m):
    x, page = card(m, m["fries"]), row(m, "Friikartulid")
    got, = x["margins"]
    assert {k: got[k] for k in ("cost_cents", "cost_bp", "price_net_cents", "price_cents")} == {
        k: page[k] for k in ("cost_cents", "cost_bp", "price_net_cents", "price_cents")}
    assert got["cost_cents"] == 100 and got["earns_cents"] == 303                     # 5.00 = 4.03 without VAT
    goods, = x["stock"]
    assert (goods["name"], goods["takes_micro"], goods["for_micro"]) == ("Kartul", 200_000, KG)
    stock = {r["warehouse_id"]: r["qty_micro"] for r in ok(m["adm"].get(f"{INV}/stock")) if r["item_id"] == m["pot"]}
    assert {w["warehouse_id"]: w["qty_micro"] for w in goods["warehouses"] if w["qty_micro"]} == stock
    assert {m["w1"], m["w2"]} <= {w["warehouse_id"] for w in goods["warehouses"]}      # an empty one can be counted too
    assert house(m, m["fries"], "w1")["supplier"] == "Talu OÜ"


def test_seven_days_of_sales_are_those_of_the_sales_report(m):
    shop, coffee = m["shop"], next(p["id"] for p in ok(m["adm"].get(f"{CAT}/products")) if p["sku"] == "KOHV")
    open_drawer(shop["till"], shop["reg"])
    sale = ok(shop["till"].sell(shop["reg"], qty=3, tendered=2000))                      # the first at the till: fries
    x = card(m, m["fries"])["sales"]
    report = ok(m["adm"].get(f"/api/v1/admin/sales-report?date_from={x['from']}&date_to={x['to']}"))
    same, = [r for r in report["by_product"] if r["product_id"] == m["fries"]]
    assert (x["qty"], x["net_cents"]) == (same["qty"], same["net_cents"]) == (3, sale["total_cents"])
    assert card(m, coffee)["sales"]["qty"] == 0


def test_a_place_manager_sees_the_own_money_and_everybodys_quantities(m):
    buy(m, m["pot"], 4, 40_00, wh="w2")
    shop = m["shop"]
    open_drawer(shop["till"], shop["reg"])
    ok(shop["till"].sell(shop["reg"]))
    boss = manager_office(shop, m["world"], shop["manager"])                          # of L1, where w1 is
    here, there = house(m, m["fries"], "w1", boss), house(m, m["fries"], "w2", boss)
    assert here["yours"] and here["supplier"] and not there["yours"]
    assert there["qty_micro"] == 4 * KG and there["supplier"] is None and there["min_qty_micro"] is None
    assert [r["cost_cents"] for r in card(m, m["fries"], boss)["margins"]] == [100]   # the harbour's dearer potatoes are not told
    assert boss.get(f"{CAT}/products/{m['fries']}/overview").status_code == 200
    assert shop["till"].get(f"{CAT}/products/{m['fries']}/overview").status_code in (401, 403)
    assert m["world"].admin("t-b").get(f"{CAT}/products/{m['fries']}/overview").status_code == 404


def count(m, qty, who=None, wh="w1", **more):
    return (who or m["adm"]).post(f"{INV}/items/{m['pot']}/count", {"warehouse_id": m[wh], "counted_qty_micro": qty, **more})


def test_a_quick_count_is_booked_at_once_and_twice_is_once(m):
    was = house(m, m["fries"], "w1")["qty_micro"]
    done = ok(count(m, was - KG))
    assert done["status"] == "posted" and done["summary"]["loss_cents"] == 500
    assert house(m, m["fries"], "w1")["qty_micro"] == was - KG
    m["world"].clock.at += timedelta(minutes=1)                                        # looked at once more, a minute later
    again = ok(count(m, was - KG))
    assert (again["summary"]["gain_cents"], again["summary"]["loss_cents"]) == (0, 0) and house(m, m["fries"], "w1")["qty_micro"] == was - KG
    assert house(m, m["fries"], "w2")["qty_micro"] == 0                               # the other warehouse stays


def test_a_refused_quick_count_leaves_nothing_behind(m):
    boss = manager_office(m["shop"], m["world"], m["shop"]["manager"])
    assert count(m, KG, boss, wh="w2").status_code == 403
    assert count(m, 0).status_code == 422                                             # nothing left has to be said
    assert count(m, -1).status_code == 422
    with m["world"].app.state.session_factory() as s:
        assert [c.status for c in s.scalars(select(StockCount))] == ["cancelled"]
    assert ok(count(m, 0, confirm_zero=True))["status"] == "posted" and house(m, m["fries"], "w1")["qty_micro"] == 0


def named(m, name, **more):
    return ok(m["adm"].post(f"{CAT}/discounts", {"name": name, "pct": 10, **more}))["id"]


def by(m, product, who=None):
    return {d["name"]: d["by"] for d in card(m, product, who)["discounts"]}


def test_the_discounts_of_a_product_and_why_it_has_them(m):
    soup = offer(m, "Supp", 400)
    group = ok(m["adm"].post(f"{CAT}/groups", {"name": "Köök"}))["id"]
    named(m, "Kõik")
    named(m, "Köögi oma", everything=False, group_ids=[group])
    one = named(m, "Supi oma", everything=False, product_ids=[soup])
    assert by(m, soup) == {"Kõik": "all", "Köögi oma": None, "Supi oma": "product"}
    p = ok(m["adm"].get(f"{CAT}/products/{soup}"))
    ok(m["adm"].put(f"{CAT}/products/{soup}", {"version": p["version"], "group_id": group}))
    assert by(m, soup)["Köögi oma"] == "group" and by(m, m["fries"])["Supi oma"] is None
    put = lambda product, on, who=None: (who or m["adm"]).post(f"{CAT}/products/{product}/discounts/{one}", {"on": on})  # noqa: E731
    assert put(soup, False).status_code == 422                                        # its only product: switch it off instead
    ok(put(m["fries"], True)); ok(put(m["fries"], True))
    assert by(m, m["fries"])["Supi oma"] == "product"
    ok(put(soup, False))
    assert by(m, soup)["Supi oma"] is None
    boss = manager_office(m["shop"], m["world"], m["shop"]["manager"])
    assert put(soup, True, boss).status_code == 403 and by(m, soup, boss)["Supi oma"] is None
    everything = next(d["id"] for d in card(m, soup)["discounts"] if d["name"] == "Kõik")
    assert m["adm"].post(f"{CAT}/products/{soup}/discounts/{everything}", {"on": False}).status_code == 409


def test_two_people_add_different_products_at_once_and_both_stay(m):
    a, b, c = (offer(m, n, 300) for n in ("Aa", "Bb", "Cc"))
    d = named(m, "Ühine", everything=False, product_ids=[a])
    with ThreadPoolExecutor(2) as pool:
        got = list(pool.map(lambda p: m["adm"].post(f"{CAT}/products/{p}/discounts/{d}", {"on": True}).status_code, (b, c)))
    assert got == [200, 200] and [by(m, p)["Ühine"] for p in (a, b, c)] == ["product"] * 3
