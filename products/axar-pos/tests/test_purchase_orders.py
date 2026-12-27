"""An order to a supplier is a document (roadmap 3.6): sent once, arriving in parts, and counted while on its way."""

import os
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import func, select

from axar_pos.models import AuthEvent, StockMovement
from test_auth import settings, shop, world  # noqa: F401  (fixtures)
from test_office_places import manager_office
from test_production import KG, kitchen  # noqa: F401  (fixture)
from test_stock_order import INV, buy, k, level, lines  # noqa: F401  (fixture)


def order(k, qty=None, *, who=None, wh=None, sup=None, on_way=0, item=None, pack=None):  # noqa: F811
    line = {"item_id": item or k["item"], "was_on_way_micro": on_way}
    line |= {"pack_id": pack[0], "pack_count": pack[1]} if pack else {"qty_micro": qty}
    return (who or k["adm"]).post(f"{INV}/orders", {"supplier_id": sup or k["sup"], "warehouse_id": wh or k["w1"], "lines": [line]})


def orders(k, who=None):  # noqa: F811
    r = (who or k["adm"]).get(f"{INV}/orders")
    assert r.status_code == 200, r.text
    return r.json()


def arrive(k, order_id, no, qty, *, post=True, status=201, **more):  # noqa: F811
    body = {"supplier_id": k["sup"], "doc_type": "invoice", "doc_no": no, "doc_date": "2026-03-10", "warehouse_id": k["w1"],
            "order_id": order_id, "lines": [{"item_id": k["item"], "qty_micro": qty, "net_cents": 100, "vat_rate_bp": 2400}], **more}
    r = k["adm"].post(f"{INV}/documents", body)
    assert r.status_code == status, r.text
    if status == 201 and post:
        assert k["adm"].post(f"{INV}/documents/{r.json()['id']}/post").status_code == 200
    return r.json()


def test_what_is_on_its_way_is_not_advised_again_until_it_is_too_little(k, world):  # noqa: F811
    level(k, 10 * KG, 20 * KG)
    assert [x["order_qty_micro"] for x in lines(k)] == [20 * KG]
    o = order(k, 8 * KG)
    assert o.status_code == 201, o.text
    x, = lines(k)                                                      # 8 of 10 on the way: still below the minimum
    assert (x["on_way_qty_micro"], x["order_qty_micro"]) == (8 * KG, 12 * KG)
    assert order(k, 2 * KG, on_way=8 * KG).status_code == 201
    assert lines(k) == []                                              # exactly the minimum is on its way
    with world.app.state.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(StockMovement).where(StockMovement.item_id == k["item"])) == 0
        assert s.scalar(select(func.count()).select_from(AuthEvent).where(AuthEvent.event == "stock.order_placed")) == 2


def test_an_order_arrives_in_parts_and_a_draft_is_not_an_arrival(k):  # noqa: F811
    level(k, 10 * KG)
    o = order(k, 10 * KG).json()
    assert (o["state"], o["lines"][0]["left_qty_micro"]) == ("open", 10 * KG)
    d = arrive(k, o["id"], "A-1", 4 * KG, post=False)
    now, = orders(k)
    assert (now["lines"][0]["arrived_qty_micro"], [(p["doc_no"], p["status"]) for p in now["papers"]]) == (0, [("A-1", "draft")])
    assert lines(k) == []
    assert k["adm"].post(f"{INV}/documents/{d['id']}/post").status_code == 200
    now, = orders(k)
    assert (now["state"], now["lines"][0]["arrived_qty_micro"], now["lines"][0]["left_qty_micro"]) == ("open", 4 * KG, 6 * KG)
    assert lines(k) == []                                              # 4 here and 6 coming
    arrive(k, o["id"], "A-2", 9 * KG)                                  # more than ordered
    now, = orders(k)
    assert (now["state"], now["lines"][0]["arrived_qty_micro"], now["lines"][0]["left_qty_micro"]) == ("arrived", 13 * KG, 0)


def test_a_draft_is_said_once_as_on_its_way_or_as_a_draft(k):  # noqa: F811
    level(k, 10 * KG)
    o = order(k, 5 * KG).json()
    arrive(k, o["id"], "A-1", 3 * KG, post=False)
    assert [(x["on_way_qty_micro"], x["draft_qty_micro"]) for x in lines(k)] == [(5 * KG, 0)]
    k["adm"].put(f"{INV}/orders/{o['id']}", {"closed": True})          # not on its way any more, but the paper still waits
    assert [(x["on_way_qty_micro"], x["draft_qty_micro"]) for x in lines(k)] == [(0, 3 * KG)]


def test_the_invoice_of_a_note_is_not_a_second_arrival(k):  # noqa: F811
    o = order(k, 10 * KG).json()
    note = arrive(k, o["id"], "S-1", 4 * KG, doc_type="delivery_note")
    buy(k, "A-9", 4 * KG, 900, matches=note["id"])
    assert orders(k)[0]["lines"][0]["arrived_qty_micro"] == 4 * KG
    note = arrive(k, o["id"], "S-2", 1 * KG, doc_type="delivery_note")
    assert "order" in arrive(k, o["id"], "A-10", 1 * KG, matches_document_id=note["id"], status=422)["message"]


def test_the_rest_does_not_come_and_that_can_be_taken_back(k):  # noqa: F811
    level(k, 10 * KG)
    o = order(k, 10 * KG).json()
    arrive(k, o["id"], "A-1", 4 * KG)
    done = k["adm"].put(f"{INV}/orders/{o['id']}", {"closed": True})
    assert done.status_code == 200 and done.json()["state"] == "closed"
    assert [(x["on_way_qty_micro"], x["order_qty_micro"]) for x in lines(k)] == [(0, 6 * KG)]      # advised again
    assert k["adm"].put(f"{INV}/orders/{o['id']}", {"closed": False}).json()["state"] == "open"
    assert lines(k) == []
    k["adm"].put(f"{INV}/orders/{o['id']}", {"closed": True})
    arrive(k, o["id"], "A-2", 6 * KG)                                  # it came after all: the goods are never refused
    assert orders(k)[0]["lines"][0]["left_qty_micro"] == 0


def test_a_corrected_paper_stays_with_its_order(k):  # noqa: F811
    o = order(k, 10 * KG).json()
    d = arrive(k, o["id"], "A-1", 4 * KG, post=False)
    new = arrive(k, None, "A-1", 5 * KG, replaces_document_id=d["id"])
    assert new["order_id"] == o["id"] and orders(k)[0]["lines"][0]["arrived_qty_micro"] == 5 * KG
    # corrected to be somebody else's paper: it was never this order
    other = k["adm"].post(f"{INV}/suppliers", {"code": "TEINE", "name": "Teine"}).json()["id"]
    d = arrive(k, o["id"], "A-2", 1 * KG, post=False)
    assert arrive(k, None, "A-2", 1 * KG, replaces_document_id=d["id"], supplier_id=other)["order_id"] is None


def test_two_people_do_not_order_the_same_twice(k):  # noqa: F811
    level(k, 10 * KG)
    assert order(k, 10 * KG).status_code == 201
    again = order(k, 10 * KG)                                          # saw the list before the first one
    assert again.status_code == 409 and "ordered" in again.json()["message"]
    assert order(k, 10 * KG, on_way=10 * KG).status_code == 201        # knows, and wants more


@pytest.mark.skipif(not os.environ.get("AXAR_TEST_PG"), reason="needs PostgreSQL")
def test_two_people_at_the_same_moment(k):  # noqa: F811
    with ThreadPoolExecutor(4) as pool:
        got = sorted(r.status_code for r in pool.map(lambda _: order(k, 10 * KG), range(4)))
    assert got == [201, 409, 409, 409] and len(orders(k)) == 1


def test_a_place_manager_orders_for_the_own_warehouse_only(k, shop, world):  # noqa: F811
    m = manager_office(shop, world, shop["manager"])
    far = order(k, 5 * KG, wh=k["w2"]).json()
    assert order(k, 5 * KG, wh=k["w2"], who=m, on_way=5 * KG).status_code == 403
    assert orders(k, m) == [] and m.put(f"{INV}/orders/{far['id']}", {"closed": True}).status_code == 403
    assert order(k, 5 * KG, who=m).status_code == 201
    assert [o["warehouse_id"] for o in orders(k, m)] == [k["w1"]]
    assert "cents" not in m.get(f"{INV}/orders").text


def test_a_wrong_order_is_refused_and_leaves_nothing(k):  # noqa: F811
    adm = k["adm"]
    other = adm.post(f"{INV}/suppliers", {"code": "TEINE", "name": "Teine"}).json()["id"]
    bag = adm.post(f"{INV}/items/{k['item']}/packs", {"name": "Kott", "qty_micro": 5 * KG, "supplier_id": other, "supplier_sku": "J"}).json()["id"]
    assert order(k, None, pack=(bag, 2)).status_code == 422            # another supplier's bag
    assert order(k, 0).status_code == 422 and order(k, KG, sup=999).status_code == 404 and order(k, KG, item=999).status_code == 404
    twice = {"supplier_id": k["sup"], "warehouse_id": k["w1"], "lines": [{"item_id": k["item"], "qty_micro": KG, "was_on_way_micro": 0}] * 2}
    assert adm.post(f"{INV}/orders", twice).status_code == 422
    assert orders(k) == []
    good = order(k, None, sup=other, pack=(bag, 2)).json()
    assert [(x["pack_name"], x["pack_count"], x["qty_micro"]) for x in good["lines"]] == [("Kott", 2, 10 * KG)]
    # a paper of another supplier, another warehouse or no order at all
    assert arrive(k, good["id"], "V-1", KG, status=422) and arrive(k, "pole", "V-2", KG, status=404)
    mine = order(k, KG, on_way=10 * KG).json()
    assert arrive(k, mine["id"], "V-3", KG, warehouse_id=k["second"], status=422)


def goods(k, who=None, wh=None, status=200):  # noqa: F811
    r = (who or k["adm"]).get(f"{INV}/orderable?warehouse_id={wh or k['w1']}")
    assert r.status_code == status, r.text
    return {x["item_id"]: x for x in r.json()["lines"]} if status == 200 else None


def test_any_goods_can_be_ordered_with_what_is_known_of_them(k):  # noqa: F811
    x = goods(k)[k["item"]]                                            # no minimum, never bought
    assert (x["min_qty_micro"], x["supplier_id"], x["pack_id"], x["unit_cost_micro"], x["order_qty_micro"]) == (None, None, None, None, 0)
    buy(k, "A-1", 4 * KG, 800)
    order(k, 3 * KG)
    x = goods(k)[k["item"]]
    assert (x["qty_micro"], x["on_way_qty_micro"], x["supplier_id"]) == (4 * KG, 3 * KG, k["sup"])
    assert x["unit_cost_micro"] is not None
    there = goods(k, wh=k["w2"])[k["item"]]                            # the numbers of that warehouse, not of this one
    assert (there["qty_micro"], there["on_way_qty_micro"]) == (0, 0)
    level(k, 10 * KG)                                                  # the same goods say the same in both lists
    low, = lines(k)
    x = goods(k)[k["item"]]
    assert {f: x[f] for f in low if f not in ("order_qty_micro", "pack_count", "net_cents")} \
        == {f: low[f] for f in low if f not in ("order_qty_micro", "pack_count", "net_cents")}


def test_goods_out_of_use_are_not_offered(k):  # noqa: F811
    new = k["adm"].post(f"{INV}/items", {"name": "Vana kaup", "kind": "ingredient", "uom": "kg"}).json()["id"]
    assert new in goods(k)
    r = k["adm"].put(f"{INV}/items/{new}/in-use", {"active": False})
    assert r.status_code == 200, r.text
    assert new not in goods(k)


def test_a_place_manager_is_offered_goods_for_the_own_warehouse_only(k, shop, world):  # noqa: F811
    m = manager_office(shop, world, shop["manager"])
    buy(k, "K-1", 4 * KG, 800, wh=k["w2"])
    goods(k, m, k["w2"], status=403)
    goods(k, wh=999, status=404)
    x = goods(k, m)[k["item"]]                                         # where another place buys, and for how much, is not said
    assert (x["supplier_id"], x["unit_cost_micro"]) == (None, None)


def test_goods_the_kitchen_makes_are_not_bought(k):  # noqa: F811
    dough = k["adm"].post(f"{INV}/items", {"name": "Tainas", "kind": "finished", "uom": "kg"}).json()["id"]
    assert dough in goods(k)
    r = k["adm"].post(f"{INV}/recipes", {"output_item_id": dough, "yield_micro": KG, "valid_from": "2026-03-01",
                                         "lines": [{"item_id": k["item"], "qty_micro": KG}]})
    assert r.status_code == 201, r.text
    assert dough not in goods(k) and k["item"] in goods(k)


def in_use(k, active, item=None):  # noqa: F811
    return k["adm"].put(f"{INV}/items/{item or k['item']}/in-use", {"active": active})


def test_goods_on_their_way_stay_in_use(k):  # noqa: F811
    """F120: else the server refuses the paper of goods that did come."""
    o = order(k, 10 * KG, wh=k["w1"]).json()
    r = in_use(k, False)
    assert r.status_code == 409 and "these goods are ordered and on their way" in r.text, r.text
    assert k["adm"].put(f"{INV}/orders/{o['id']}", {"closed": True}).status_code == 200    # nothing more comes
    assert in_use(k, False).status_code == 200
    back = k["adm"].put(f"{INV}/orders/{o['id']}", {"closed": False})                      # it comes after all
    assert back.status_code == 409 and "these goods are out of use" in back.text
    assert orders(k)[0]["state"] == "closed"                                               # refused whole
    assert in_use(k, True).status_code == 200
    assert k["adm"].put(f"{INV}/orders/{o['id']}", {"closed": False}).json()["state"] == "open"


def test_only_what_is_still_missing_holds_the_goods(k):  # noqa: F811
    other = k["adm"].post(f"{INV}/items", {"sku": "SOOL", "name": "Sool", "kind": "ingredient", "uom": "kg"}).json()["id"]
    line = {"was_on_way_micro": 0, "qty_micro": 2 * KG}
    o = k["adm"].post(f"{INV}/orders", {"supplier_id": k["sup"], "warehouse_id": k["w1"], "lines": [
        {"item_id": k["item"], **line}, {"item_id": other, **line}]}).json()
    note = arrive(k, o["id"], "A-1", 2 * KG)
    back = k["adm"].post(f"{INV}/documents/{note['id']}/returns", {"item_id": k["item"], "qty_micro": 2 * KG, "return_no": "T-1"})
    assert back.status_code in (200, 201), back.text                                       # came, went back: none left
    assert in_use(k, False).status_code == 200                                             # its line is done
    assert in_use(k, False, other).status_code == 409                                      # this one still comes
    # closing and reopening asks only about what is missing, not about the goods that came
    for closed in (True, False):
        assert k["adm"].put(f"{INV}/orders/{o['id']}", {"closed": closed}).status_code == 200


@pytest.mark.skipif(not os.environ.get("AXAR_TEST_PG"), reason="needs PostgreSQL")
def test_ordering_and_taking_out_of_use_at_the_same_moment(k):  # noqa: F811
    for n in range(6):
        item = k["adm"].post(f"{INV}/items", {"sku": f"K-{n}", "name": f"Kaup {n}", "kind": "ingredient", "uom": "kg"}).json()["id"]
        with ThreadPoolExecutor(2) as pool:
            a = pool.submit(order, k, KG, item=item)
            time.sleep(n * 0.01)                                       # each of them comes first at times
            b = pool.submit(in_use, k, False, item)
            assert sorted((a.result().status_code, b.result().status_code)) in ([200, 409], [201, 409])


def test_goods_nobody_ordered_on_the_paper_of_an_order_are_said(k):  # noqa: F811
    """F121: the draft of an open order hides only what that order still waits for."""
    level(k, 10 * KG)
    other = k["adm"].post(f"{INV}/items", {"sku": "SOOL", "name": "Sool", "kind": "ingredient", "uom": "kg"}).json()["id"]
    o = order(k, 5 * KG, item=other).json()
    arrive(k, o["id"], "A-1", 3 * KG, post=False)                      # the supplier sent flour with the salt
    assert [(x["on_way_qty_micro"], x["draft_qty_micro"]) for x in lines(k)] == [(0, 3 * KG)]


def test_more_on_the_drafts_than_the_order_still_waits_for_is_said_once(k):  # noqa: F811
    level(k, 20 * KG)
    o = order(k, 5 * KG).json()
    arrive(k, o["id"], "A-1", 2 * KG)
    arrive(k, o["id"], "A-2", 2 * KG, post=False)                      # 3 still missing, 2 of them on paper
    said = lambda: [(x["qty_micro"], x["on_way_qty_micro"], x["draft_qty_micro"]) for x in lines(k)]  # noqa: E731
    assert said() == [(2 * KG, 3 * KG, 0)]
    arrive(k, o["id"], "A-3", 4 * KG, post=False)                      # 6 on two papers: 3 more than missing
    assert said() == [(2 * KG, 3 * KG, 3 * KG)]
    k["adm"].put(f"{INV}/orders/{o['id']}", {"closed": True})
    assert said() == [(2 * KG, 0, 6 * KG)]
