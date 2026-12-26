"""Minimums per warehouse and the list of what to order (roadmap 3.6)."""

import os
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from axar_pos import stock_order
from axar_pos.models import AuthEvent, StockMovement
from test_auth import settings, shop, world  # noqa: F401  (fixtures)
from test_office_places import manager_office
from test_production import KG, kitchen  # noqa: F401  (fixture)
from test_receipt_turns import _waiting

INV = "/api/v1/inventory"


@pytest.fixture
def k(kitchen, shop):  # noqa: F811
    adm = kitchen["adm"]
    w2 = adm.post(f"{INV}/warehouses", {"location_id": shop["loc"], "code": "TEINE", "name": "Teine ladu"})
    assert w2.status_code == 201, w2.text
    sup = adm.get(f"{INV}/suppliers").json()[0]["id"]
    # clean goods: whatever the shared kitchen has bought does not count here
    item = adm.post(f"{INV}/items", {"sku": "JAHU", "name": "Jahu", "kind": "ingredient", "uom": "kg"}).json()["id"]
    return {**kitchen, "second": w2.json()["id"], "sup": sup, "item": item}


def level(k, low, target=None, *, wh=None, was=(None, None), item=None, who=None):
    return (who or k["adm"]).put(f"{INV}/levels", {"warehouse_id": wh or k["w1"], "lines": [
        {"item_id": item or k["item"], "min_qty_micro": low, "target_qty_micro": target,
         "was_min": was[0], "was_target": was[1]}]})


def buy(k, no, qty, net, *, wh=None, sup=None, day="2026-03-10", post=True, pack=None, kind="invoice", matches=None):
    line = {"item_id": k["item"], "net_cents": net, "vat_rate_bp": 2400}
    line |= {"pack_id": pack[0], "pack_count": pack[1]} if pack else {"qty_micro": qty}
    r = k["adm"].post(f"{INV}/documents", {"supplier_id": sup or k["sup"], "doc_type": kind, "doc_no": no, "doc_date": day,
                                           "warehouse_id": wh or k["w1"], "matches_document_id": matches, "lines": [line]})
    assert r.status_code == 201, r.text
    if post:
        p = k["adm"].post(f"{INV}/documents/{r.json()['id']}/post")
        assert p.status_code == 200, p.text
    return r.json()["id"]


def lines(k, who=None):
    r = (who or k["adm"]).get(f"{INV}/to-order")
    assert r.status_code == 200, r.text
    return [x for x in r.json()["lines"] if x["item_id"] == k["item"]]


def test_below_the_minimum_only_and_each_warehouse_on_its_own(k):
    buy(k, "N-1", 5 * KG, 1000)
    assert level(k, 5 * KG, 12 * KG).status_code == 200
    assert lines(k) == []                                              # exactly the minimum is still enough
    assert level(k, 3 * KG, wh=k["second"]).status_code == 200         # nothing there; no target: up to the minimum
    assert [(x["warehouse_id"], x["order_qty_micro"]) for x in lines(k)] == [(k["second"], 3 * KG)]
    assert level(k, 5 * KG + 1, 12 * KG, was=(5 * KG, 12 * KG)).status_code == 200
    x = next(x for x in lines(k) if x["warehouse_id"] == k["w1"])
    assert (x["qty_micro"], x["order_qty_micro"], x["supplier_id"], x["net_cents"]) == (5 * KG, 7 * KG, k["sup"], 1400)


def test_whole_packs_of_the_last_purchase_and_its_price(k):
    adm = k["adm"]
    other = adm.post(f"{INV}/suppliers", {"code": "TEINE", "name": "Teine Tarnija"}).json()["id"]
    bag = adm.post(f"{INV}/items/{k['item']}/packs", {"name": "Kott 5 kg", "qty_micro": 5 * KG, "supplier_id": other,
                                                      "supplier_sku": "J-5"}).json()["id"]
    buy(k, "N-1", 1 * KG, 900, day="2026-03-09")
    buy(k, "N-2", None, 1000, sup=other, pack=(bag, 1), day="2026-03-10")
    assert level(k, 10 * KG, 17 * KG).status_code == 200
    x, = lines(k)                                                      # 6 kg there, 11 missing: 3 bags
    assert (x["supplier_id"], x["pack_name"], x["pack_count"], x["order_qty_micro"], x["supplier_code"]) == \
        (other, "Kott 5 kg", 3, 15 * KG, "J-5")
    newest = adm.get(f"{INV}/items/{k['item']}/last-prices").json()[0]
    assert x["unit_cost_micro"] == newest["unit_cost_micro"] and x["net_cents"] == 3000
    assert adm.put(f"{INV}/packs/{bag}", {"active": False}).status_code == 200
    x, = lines(k)                                                      # the bag is no longer sold: plain kilos
    assert (x["pack_name"], x["pack_count"], x["order_qty_micro"], x["supplier_code"]) == (None, None, 11 * KG, None)


def test_goods_never_bought_have_no_supplier_and_no_price(k):
    level(k, 2 * KG)
    x, = lines(k)
    assert (x["supplier_id"], x["unit_cost_micro"], x["net_cents"], x["made"]) == (None, None, None, False)


def test_goods_made_here_are_not_ordered_from_anybody(k):
    adm = k["adm"]
    out = adm.post(f"{INV}/items", {"sku": "TAIGEN", "name": "Taigen", "kind": "finished", "uom": "kg"}).json()["id"]
    r = adm.post(f"{INV}/recipes", {"output_item_id": out, "valid_from": "2026-01-01", "yield_micro": KG,
                                    "lines": [{"item_id": k["item"], "qty_micro": KG}]})
    assert r.status_code == 201, r.text
    buy({**k, "item": out}, "ERAND-1", KG, 700)                         # bought once all the same: still made here
    assert level(k, 2 * KG, item=out).status_code == 200
    x = next(x for x in adm.get(f"{INV}/to-order").json()["lines"] if x["item_id"] == out)
    assert (x["made"], x["supplier_id"], x["net_cents"]) == (True, None, None)


def test_what_stands_on_a_draft_is_said_once(k):
    level(k, 9 * KG)
    note = buy(k, "SL-1", 2 * KG, 0, kind="delivery_note")
    buy(k, "A-1", 2 * KG, 500, post=False, matches=note)               # the paper of the same goods: nothing more comes
    assert lines(k)[0]["draft_qty_micro"] == 0
    buy(k, "A-2", 3 * KG, 500, post=False)
    buy(k, "A-3", 4 * KG, 500, post=False, wh=k["second"])
    x, = lines(k)
    assert (x["draft_qty_micro"], x["order_qty_micro"]) == (3 * KG, 7 * KG)


def test_goods_that_did_not_come_say_nothing(k):
    """F108: a paper checked line by line counts what arrived, for the supplier and for what is on its way."""
    adm = k["adm"]
    other = adm.post(f"{INV}/suppliers", {"code": "TEINE", "name": "Teine Tarnija"}).json()["id"]
    buy(k, "N-1", 2 * KG, 1000)
    level(k, 9 * KG)
    d = adm.post(f"{INV}/documents", {
        "supplier_id": other, "doc_type": "invoice", "doc_no": "K-9", "doc_date": "2026-03-11", "warehouse_id": k["w1"],
        "review": True, "lines": [{"item_id": k["item"], "qty_micro": 5 * KG, "net_cents": 500, "vat_rate_bp": 2400},
                                  {"item_id": k["pot"], "qty_micro": KG, "net_cents": 500, "vat_rate_bp": 2400}]}).json()["id"]
    assert lines(k)[0]["draft_qty_micro"] == 5 * KG                    # not checked yet: as the paper says
    assert adm.post(f"{INV}/documents/{d}/lines/2/check", {"status": "ok"}).status_code == 200
    r = adm.post(f"{INV}/documents/{d}/lines/1/check", {"status": "short", "received_qty_micro": 0})
    assert r.status_code == 200, r.text
    assert lines(k)[0]["draft_qty_micro"] == 0
    assert adm.post(f"{INV}/documents/{d}/post").status_code == 200
    x, = lines(k)
    assert (x["supplier_id"], x["net_cents"], x["order_qty_micro"]) == (k["sup"], 3500, 7 * KG)


def test_a_save_is_whole_repeatable_and_never_over_somebody_else(k):
    adm = k["adm"]
    assert level(k, 5 * KG, 9 * KG).json() == {"changed": 1}
    assert level(k, 5 * KG, 9 * KG).json() == {"changed": 0}           # the same save sent twice
    r = level(k, 6 * KG, was=(4 * KG, None))
    assert r.status_code == 409 and "meanwhile" in r.text
    r = adm.put(f"{INV}/levels", {"warehouse_id": k["w1"], "lines": [
        {"item_id": k["pot"], "min_qty_micro": KG, "target_qty_micro": None, "was_min": None, "was_target": None},
        {"item_id": k["item"], "min_qty_micro": KG, "target_qty_micro": None, "was_min": None, "was_target": None}]})
    assert r.status_code == 409
    seen = {x["item_id"]: (x["min_qty_micro"], x["target_qty_micro"])
            for x in adm.get(f"{INV}/levels?warehouse_id={k['w1']}").json()}
    assert seen[k["pot"]] == (None, None) and seen[k["item"]] == (5 * KG, 9 * KG)
    assert level(k, None, was=(5 * KG, 9 * KG)).json() == {"changed": 1} and lines(k) == []


@pytest.mark.skipif(not os.environ.get("AXAR_TEST_PG"), reason="SQLite has one writer at a time")
def test_the_second_waits_for_the_first_and_is_told(k, world):  # noqa: F811
    """Nothing is there yet, and the second person saves while the first has not finished."""
    with world.app.state.session_factory() as s, ThreadPoolExecutor(1) as pool:
        stock_order.set_levels(s, "t-a", k["w1"], [{"item_id": k["item"], "min_qty_micro": 3 * KG, "target_qty_micro": None,
                                                    "was_min": None, "was_target": None}],
                               actor="esimene", now=world.app.state.settings.clock())
        second = pool.submit(level, k, 4 * KG)
        _waiting(world.app.state.session_factory, 1)
        s.commit()
        answer = second.result(10)
    assert answer.status_code == 409 and "meanwhile" in answer.text, answer.text
    assert lines(k)[0]["min_qty_micro"] == 3 * KG


@pytest.mark.parametrize("low, target, words", [(None, KG, "needs its minimum"), (2 * KG, KG, "below the minimum")])
def test_numbers_that_make_no_sense(k, low, target, words):
    r = level(k, low, target)
    assert r.status_code == 422 and words in r.text


def test_goods_twice_and_goods_out_of_use(k):
    adm = k["adm"]
    one = {"item_id": k["item"], "min_qty_micro": KG, "target_qty_micro": None, "was_min": None, "was_target": None}
    r = adm.put(f"{INV}/levels", {"warehouse_id": k["w1"], "lines": [one, one]})
    assert r.status_code == 422 and "twice" in r.text
    assert level(k, KG).status_code == 200 and len(lines(k)) == 1
    assert adm.put(f"{INV}/items/{k['item']}/in-use", {"active": False}).status_code == 200
    assert lines(k) == [] and level(k, 2 * KG, was=(KG, None)).status_code == 409


def test_who_may_and_what_is_left_behind(k, shop, world):  # noqa: F811
    """Real identity. A place sets and sees its own warehouse; every change is in the audit; no stock moves."""
    with world.app.state.session_factory() as s:
        before = len(s.scalars(select(StockMovement.id)).all())
    boss = manager_office(shop, world, shop["manager"])
    assert level(k, KG, who=boss).status_code == 200
    far = k["w2"]                                                      # the warehouse of another place
    assert level(k, KG, wh=far, who=boss).status_code == 403
    assert boss.get(f"{INV}/levels?warehouse_id={far}").status_code == 403
    assert level(k, KG, wh=far).status_code == 200
    assert {x["warehouse_id"] for x in lines(k)} == {k["w1"], far}
    seen = boss.get(f"{INV}/to-order").json()
    assert far not in seen["warehouses"] and {x["warehouse_id"] for x in seen["lines"]} == {k["w1"]}
    b = world.admin(tenant="t-b")
    assert level(k, KG, who=b).status_code == 404 and b.get(f"{INV}/to-order").json()["lines"] == []
    assert shop["till"].get(f"{INV}/to-order").status_code in (401, 403)
    assert level(k, KG, who=shop["till"]).status_code in (401, 403)
    with world.app.state.session_factory() as s:
        assert len(s.scalars(select(AuthEvent).where(AuthEvent.event == "stock.level_changed")).all()) == 2
        assert len(s.scalars(select(StockMovement.id)).all()) == before


def test_a_place_orders_by_its_own_purchases(k, shop, world):  # noqa: F811
    """F111 in the order list: the supplier, the pack and the price come from papers of the caller's own warehouses."""
    adm, far = k["adm"], k["w2"]
    boss = manager_office(shop, world, shop["manager"])
    other = adm.post(f"{INV}/suppliers", {"code": "TEINE", "name": "Teise koha tarnija"}).json()["id"]
    small, big = (adm.post(f"{INV}/items/{k['item']}/packs", {"name": f"Kott {n} kg", "qty_micro": n * KG}).json()["id"]
                  for n in (5, 10))
    assert level(k, 12 * KG).status_code == 200

    def seen(who):
        x, = lines(k, who)
        return x["supplier_id"], x["pack_name"], x["order_qty_micro"], x["net_cents"]

    note = buy(k, "KAUGE-1", None, 9000, wh=far, sup=other, pack=(big, 1), day="2026-03-10", kind="delivery_note")
    assert seen(boss) == (None, None, 12 * KG, None)                   # only another place has bought it: say nothing
    assert seen(adm) == (other, "Kott 10 kg", 20 * KG, 18000)
    buy(k, "OMA-1", None, 2500, pack=(small, 1), day="2026-03-09")     # older, same goods: 5 kg for 25 €
    assert seen(boss) == (k["sup"], "Kott 5 kg", 10 * KG, 5000)        # 7 kg missing: 2 bags
    assert seen(adm) == (other, "Kott 10 kg", 10 * KG, 9000)
    # the office books the invoice of the far note under this warehouse: still the far place's goods and price
    buy(k, "OMA-ARVE", None, 9500, sup=other, pack=(big, 1), day="2026-03-10", matches=note)
    assert seen(boss) == (k["sup"], "Kott 5 kg", 10 * KG, 5000)
    # the same supplier cheaper elsewhere: own price stays
    buy(k, "KAUGE-2", 1 * KG, 100, wh=far, day="2026-03-10")
    assert seen(boss) == (k["sup"], "Kott 5 kg", 10 * KG, 5000)
    prices = boss.get(f"{INV}/items/{k['item']}/last-prices").json()
    assert [(p["supplier_id"], p["doc_no"]) for p in prices] == [(k["sup"], "OMA-1")]
