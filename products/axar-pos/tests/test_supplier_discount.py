"""A supplier puts the price down after the invoice: the cost of the goods follows, wherever they are now.

All amounts are worked out by hand. Bottles: "10 PCS" is ten of them."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text

from test_collective_invoice import I, b, line, ok, paper, posted, proof  # noqa: F401  (fixture)
from test_late_invoice_refund import PCS, k, refund, sell, stock  # noqa: F401  (fixture)
from test_supplier_credit import CR, back, credit, owed


def books(k):  # noqa: F811
    r = ok(k["m"].get(f"{I}/reconciliation"))
    assert r["ok"], r["mismatches"]
    return stock(k), r["cogs_cents"], r["price_variance_open_cents"]


def off(k, doc, cents, no="KR-1", item=None):  # noqa: F811
    return credit(k, [(f"discount:{doc}" + (f":{item}" if item else ""), cents)], no)


@pytest.fixture
def inv(b):  # noqa: F811
    """Ten bottles straight from an invoice, 1,00 each."""
    b["inv"] = posted(b["m"], paper(b["m"], b["sup"], b["wh"], "A-1", [line(b["bottle"], 10 * PCS, 1_000)], doc_type="invoice"))
    return b


def test_the_cost_goes_down_where_the_goods_are_and_back_when_the_note_is_taken_back(inv):
    sale = sell(inv, 4)
    assert books(inv) == ((6, 600), 400, 0)
    c = ok(off(inv, inv["inv"], 200))
    assert c["placed"] == {"stock_cents": -120, "cogs_cents": -80, "open_cents": 0} and c["net_cents"] == c["owed_cents"] == 200
    assert books(inv) == ((6, 480), 320, 0)
    refund(inv, sale, 1)
    assert books(inv) == ((7, 560), 240, 0)                                 # a bottle came back at the lower price
    gone = ok(inv["m"].post(f"{CR}/{c['id']}/cancel"))
    assert gone["cancelled"] and gone["placed"]["open_cents"] == 0
    refund(inv, sale, 3)
    assert books(inv) == ((10, 1_000), 0, 0)
    assert inv["m"].post(f"{CR}/{c['id']}/cancel").status_code == 409


def test_the_same_note_twice_is_one_and_another_note_may_put_it_down_again(inv):
    ok(off(inv, inv["inv"], 200), (201,))
    ok(off(inv, inv["inv"], 200), (200,))
    ok(off(inv, inv["inv"], 200, item=inv["bottle"]), (200,))                # the invoice has only these goods
    assert off(inv, inv["inv"], 300).status_code == 409
    other_day = {"supplier_id": inv["sup"], "credit_no": "KR-1", "credit_date": "2026-03-09",
                 "lines": [{"source": f"discount:{inv['inv']}", "net_cents": 200}]}
    assert inv["m"].post(CR, other_day).status_code == 409                  # the same number on another day is another paper
    assert books(inv)[0] == (10, 800)
    ok(off(inv, inv["inv"], 300, "KR-2"), (201,))
    assert books(inv)[0] == (10, 500)
    assert ok(inv["m"].get(f"{CR}/discountable?supplier_id={inv['sup']}"))[0]["left_cents"] == 500
    r = off(inv, inv["inv"], 501, "KR-3")
    assert r.status_code in (400, 422) and "not more than the goods cost" in r.text
    ok(off(inv, inv["inv"], 500, "KR-3"))
    assert books(inv)[0] == (10, 0) and ok(inv["m"].get(f"{CR}/discountable?supplier_id={inv['sup']}")) == []


def test_one_of_the_goods_or_all_of_them_by_what_they_cost(b):  # noqa: F811
    salt = ok(b["m"].post(f"{I}/items", {"sku": "SOOL", "name": "Sool", "kind": "ingredient", "uom": "pcs"}))["id"]
    d = posted(b["m"], paper(b["m"], b["sup"], b["wh"], "A-1", [line(b["bottle"], 10 * PCS, 1_000), line(salt, 3 * PCS, 500)],
                             doc_type="invoice"))
    value = lambda: {x["item_id"]: x["value_cents"] for x in ok(b["m"].get(f"{I}/stock"))}  # noqa: E731
    ok(off(b, d, 100, "KR-1", item=salt))
    assert value() == {b["bottle"]: 1_000, salt: 400}
    c = ok(off(b, d, 150, "KR-2"))
    assert sorted(x["net_cents"] for x in c["lines"]) == [43, 107] and value() == {b["bottle"]: 893, salt: 357}      # 10,00 and 4,00 were left
    both = credit(b, [(f"discount:{d}", 15), (f"discount:{d}:{salt}", 10)], "KR-3")
    assert both.status_code in (400, 422) and value() == {b["bottle"]: 893, salt: 357}


def test_the_whole_invoice_is_put_down_by_what_is_left_of_each_price(b):  # noqa: F811
    """The amount the office shows as left can be credited to the last cent, also after one of the goods was put down."""
    salt = ok(b["m"].post(f"{I}/items", {"sku": "SOOL", "name": "Sool", "kind": "ingredient", "uom": "pcs"}))["id"]
    d = posted(b["m"], paper(b["m"], b["sup"], b["wh"], "A-1", [line(b["bottle"], 10 * PCS, 1_000), line(salt, 3 * PCS, 500)],
                             doc_type="invoice"))
    ok(off(b, d, 400, "KR-1", item=salt))
    ok(off(b, d, 550, "KR-2"), (201,))
    value = {x["item_id"]: x["value_cents"] for x in ok(b["m"].get(f"{I}/stock"))}
    assert value == {b["bottle"]: 500, salt: 50}
    ok(off(b, d, 550, "KR-3"), (201,))
    ok(off(b, d, 550, "KR-2"), (200,))                                      # sent again later: still the same paper
    assert [x["value_cents"] for x in ok(b["m"].get(f"{I}/stock"))] == [0, 0] and books(b)[1:] == (0, 0)


def test_vat_that_is_a_cost_goes_down_with_the_price(b):  # noqa: F811
    d = posted(b["m"], paper(b["m"], b["sup"], b["wh"], "A-1", [line(b["bottle"], 10 * PCS, 1_000) | {"vat_recoverable": False}],
                             doc_type="invoice"))
    assert books(b)[0] == (10, 1_240)
    c = ok(off(b, d, 100))
    assert c["net_cents"] == 100 and books(b)[0] == (10, 1_116)
    ok(b["m"].post(f"{CR}/{c['id']}/cancel"))
    assert books(b)[0] == (10, 1_240)


def test_goods_of_two_notes_that_never_met_keep_their_own_part(b):  # noqa: F811
    n1 = b["came"]("SL-1", 10 * PCS, 1_000)
    sell(b, 10)
    n2 = b["came"]("SL-2", 10 * PCS, 1_000)
    d = posted(b["m"], b["say"]("K", [line(b["bottle"], 10 * PCS, 1_500, n1), line(b["bottle"], 10 * PCS, 500, n2)], [n1, n2]))
    assert books(b) == ((10, 500), 1_500, 0)
    ok(off(b, d, 200))
    assert books(b) == ((10, 450), 1_350, 0)


def test_what_cannot_be_told_for_certain_stays_open(inv):
    posted(inv["m"], paper(inv["m"], inv["sup"], inv["wh"], "A-0", [line(inv["bottle"], 10 * PCS, 0)], doc_type="invoice"))
    sell(inv, 10)                                                           # twenty at 0,50; ten are left, worth 5,00
    assert books(inv) == ((10, 500), 500, 0)
    c = ok(off(inv, inv["inv"], 800))
    assert c["placed"] == {"stock_cents": -500, "cogs_cents": 0, "open_cents": -300}    # never worth less than nothing
    assert books(inv) == ((10, 0), 500, -300)
    ok(inv["m"].post(f"{CR}/{c['id']}/cancel"))
    assert books(inv) == ((10, 500), 500, 0)                                            # exactly as it stood


def test_goods_sent_back_are_owed_at_the_price_that_was_put_down(inv):
    back(inv, inv["inv"], 4 * PCS)
    assert [x["net_cents"] for x in owed(inv)] == [400]
    c = ok(off(inv, inv["inv"], 200))
    assert [x["net_cents"] for x in owed(inv)] == [320]
    assert c["placed"] == {"stock_cents": -120, "cogs_cents": 0, "open_cents": -80} and books(inv)[0] == (6, 480)
    settled = credit(inv, [(owed(inv)[0]["source"], 320), (f"discount:{inv['inv']}", 100)], "KR-2")      # both on one paper
    assert ok(settled)["net_cents"] == 420 and owed(inv) == []


def test_only_a_posted_invoice_of_the_supplier_has_a_price_to_put_down(inv):
    note = inv["came"]("SL-9", PCS, 100)
    draft = ok(paper(inv["m"], inv["sup"], inv["wh"], "A-9", [line(inv["bottle"], PCS, 100)], doc_type="invoice"))["id"]
    other = ok(inv["m"].post(f"{I}/suppliers", {"code": "MUU", "name": "Muu"}))["id"]
    before = books(inv)
    for x in (note, draft, f"{inv['inv']}:999", f"{inv['inv']}:{inv['bottle']}:1", "x", ""):
        assert credit(inv, [(f"discount:{x}", 10)]).status_code in (400, 404, 409, 422), x
    assert credit(inv, [(f"discount:{inv['inv']}", 10)], sup=other).status_code in (400, 409, 422)
    assert books(inv) == before and ok(inv["m"].get(CR)) == []


def test_pressed_many_times_at_once_the_price_goes_down_once(inv):
    with ThreadPoolExecutor(4) as pool:
        said = sorted(r.status_code for r in pool.map(lambda _: off(inv, inv["inv"], 200), range(4)))
        assert said == [200, 200, 200, 201]
        many = sorted(r.status_code for r in pool.map(lambda i: off(inv, inv["inv"], 300, f"M-{i}"), range(4)))
    assert many[:2] == [201, 201] and all(c in (400, 409, 422) for c in many[2:])          # 8,00 were left: two of 3,00
    assert books(inv)[0] == (10, 200)


def test_a_lost_part_of_a_discount_is_found_by_the_check(inv):
    sell(inv, 4)
    ok(off(inv, inv["inv"], 200))
    with inv["app"].state.session_factory.begin() as s:
        s.execute(text("UPDATE late_cost_shares SET amount_cents = amount_cents + 1 WHERE credit_id <> 0"))
    r = ok(inv["m"].get(f"{I}/reconciliation"))
    assert not r["ok"] and [x["reason"] for x in r["mismatches"]] == ["supplier_discount"]


def test_the_proof_of_the_invoice_is_not_mixed_with_its_discount(b):  # noqa: F811
    note = b["came"]("SL-1", 10 * PCS, 900)
    d = posted(b["m"], paper(b["m"], b["sup"], b["wh"], "A-1", [line(b["bottle"], 10 * PCS, 1_000)], doc_type="invoice",
                             matches_document_id=note))
    was = proof(b, d)
    posted(b["m"], paper(b["m"], b["sup"], b["wh"], "A-0", [line(b["bottle"], 10 * PCS, 0)], doc_type="invoice"))
    sell(b, 10)
    assert was["status"] == "balanced" and ok(off(b, d, 800))["placed"]["open_cents"] == -300
    assert proof(b, d) == was and books(b) == ((10, 0), 500, -300)
