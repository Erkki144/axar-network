"""A supplier's credit note: what the supplier owes back is found, settled once, and never moves stock again.

All amounts are worked out by hand. Bottles: "10 PCS" is ten of them."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from test_collective_invoice import DOCS, I, b, line, ok, paper, posted  # noqa: F401  (fixture)
from test_late_invoice_refund import PCS, k, stock  # noqa: F401  (fixture)

CR = f"{I}/credits"


def back(k, doc, qty, no="T-1", who=None):  # noqa: F811
    return ok((who or k["m"]).post(f"{DOCS}/{doc}/returns", {"item_id": k["bottle"], "qty_micro": qty, "return_no": no}))


def owed(k, who=None):  # noqa: F811
    return ok((who or k["m"]).get(f"{CR}/owed"))


def credit(k, lines, no="KR-1", who=None, sup=None, day="2026-03-10"):  # noqa: F811
    return (who or k["m"]).post(CR, {"supplier_id": sup or k["sup"], "credit_no": no, "credit_date": day,
                                     "lines": [{"source": x, "net_cents": c} for x, c in lines]})


@pytest.fixture
def two(b):  # noqa: F811
    """Ten bottles at 1,00 and ten at 2,00: a bottle on the shelf costs 1,50. Four of the dearer ones go back."""
    b["came"]("SL-1", 10 * PCS, 1_000)
    b["doc"] = b["came"]("SL-2", 10 * PCS, 2_000)
    back(b, b["doc"], 4 * PCS)
    return b


def test_goods_sent_back_are_owed_at_the_price_they_were_bought_for(two):
    [x] = owed(two)
    assert (x["kind"], x["net_cents"], x["stock_cents"], x["qty_micro"], x["paper"], x["doc_no"]) == ("return", 800, 600, 4 * PCS, "T-1", "SL-2")
    before = stock(two)
    r = credit(two, [(x["source"], 750)])
    assert r.status_code == 201
    [c] = ok(two["m"].get(CR))
    assert (c["credit_no"], c["net_cents"], c["owed_cents"], c["cancelled"]) == ("KR-1", 750, 800, False)
    assert c["lines"][0]["stock_cents"] == 600
    assert owed(two) == [] and stock(two) == before                    # the goods left with the return already


def test_the_price_of_the_invoice_counts_when_it_came_later(two):
    src = owed(two)[0]["source"]
    draft = ok(two["say"]("A-1", [line(two["bottle"], 10 * PCS, 3_000)], [two["doc"]]))["id"]
    assert owed(two)[0]["net_cents"] == 800                            # a draft is not yet a price
    ok(two["m"].post(f"{DOCS}/{draft}/post"))
    assert [(x["source"], x["net_cents"]) for x in owed(two)] == [(src, 1_200)]


def test_the_note_of_a_collective_invoice_has_its_own_price(b):  # noqa: F811
    n = [b["came"](f"SL-{i}", 10 * PCS, 1_000) for i in (1, 2)]
    back(b, n[1], 5 * PCS)
    posted(b["m"], b["say"]("K", [line(b["bottle"], 10 * PCS, 1_000, n[0]), line(b["bottle"], 10 * PCS, 1_400, n[1])], n))
    assert [x["net_cents"] for x in owed(b)] == [700]


@pytest.mark.parametrize("kind, owes", [("invoice", 300), ("delivery_note", None)])
def test_goods_that_never_came_are_owed_by_the_invoice_that_charged_them(b, kind, owes):  # noqa: F811
    d = ok(paper(b["m"], b["sup"], b["wh"], "A-7", [line(b["bottle"], 10 * PCS, 1_000)], doc_type=kind, review=True))["id"]
    ok(b["m"].post(f"{DOCS}/{d}/lines/1/check", {"status": "short", "received_qty_micro": 7 * PCS}))
    assert owed(b) == []                                               # nothing is owed on a draft
    ok(b["m"].post(f"{DOCS}/{d}/post"))
    assert [(x["kind"], x["net_cents"], x["qty_micro"], x["stock_cents"]) for x in owed(b)] == ([("claim", owes, 3 * PCS, None)] if owes else [])
    if owes:
        ok(credit(b, [(f"claim:{d}:1", owes)]))
        assert owed(b) == [] and stock(b) == (7, 700)


def test_one_thing_is_settled_once_and_a_repeat_adds_nothing(two):
    src = owed(two)[0]["source"]
    first = credit(two, [(src, 800)])
    again = credit(two, [(src, 800)])                                  # a double press, or the answer was lost
    assert (first.status_code, again.status_code) == (201, 200) and first.json() == again.json()
    assert credit(two, [(src, 799)]).status_code == 409                # the same number, another content
    assert credit(two, [(src, 800)], no="KR-2").status_code == 409     # another note for the same goods
    assert len(ok(two["m"].get(CR))) == 1


def test_a_note_written_down_wrong_is_taken_back_and_can_be_written_again(two):
    src = owed(two)[0]["source"]
    c = ok(credit(two, [(src, 80)]))["id"]
    ok(two["m"].post(f"{CR}/{c}/cancel"))
    assert two["m"].post(f"{CR}/{c}/cancel").status_code == 409
    assert [x["source"] for x in owed(two)] == [src]
    ok(credit(two, [(src, 800)]))
    assert [(x["net_cents"], x["cancelled"]) for x in ok(two["m"].get(CR))] == [(800, False), (80, True)]


def test_what_is_not_owed_cannot_be_credited(two):
    src = owed(two)[0]["source"]
    other = ok(two["m"].post(f"{I}/suppliers", {"code": "MUU", "name": "Muu"}))["id"]
    for lines, more in (([("return:999", 100)], {}), ([("x", 100)], {}), ([(src, 100), (src, 100)], {}), ([(src, 0)], {}),
                        ([(src, -5)], {}), ([], {}), ([(src, 100)], {"sup": other}), ([(src, 100)], {"sup": 999}), ([(src, 100)], {"no": "  "})):
        assert credit(two, lines, **more).status_code in (400, 404, 409, 422), (lines, more)
    assert ok(two["m"].get(CR)) == []


def test_two_people_at_once_settle_it_once(two):
    src = owed(two)[0]["source"]
    with ThreadPoolExecutor(4) as pool:
        same = list(pool.map(lambda _: credit(two, [(src, 800)]).status_code, range(4)))
    assert sorted(same) == [200, 200, 200, 201]
    back(two, two["doc"], PCS, "T-2")
    src = owed(two)[0]["source"]
    with ThreadPoolExecutor(4) as pool:
        other = list(pool.map(lambda i: credit(two, [(src, 200)], no=f"X-{i}").status_code, range(4)))
    assert sorted(other) == [201, 409, 409, 409]


def test_goods_that_came_right_or_too_many_are_not_owed(b):  # noqa: F811
    d = ok(paper(b["m"], b["sup"], b["wh"], "A-8", [line(b["bottle"], 10 * PCS, 1_000), line(b["bottle"], 5 * PCS, 500),
                                                    line(b["bottle"], 2 * PCS, 200)], doc_type="invoice", review=True))["id"]
    for n, check in ((1, {"status": "ok"}), (2, {"status": "extra", "received_qty_micro": 6 * PCS}),
                     (3, {"status": "damaged", "received_qty_micro": PCS, "note": "katki"})):
        ok(b["m"].post(f"{DOCS}/{d}/lines/{n}/check", check))
    ok(b["m"].post(f"{DOCS}/{d}/post"))
    assert [(x["source"], x["net_cents"], x["qty_micro"]) for x in owed(b)] == [(f"claim:{d}:3", 100, PCS)]
