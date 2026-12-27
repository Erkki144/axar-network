"""One supplier invoice for several delivery notes: the goods are in stock already, only their price is put right.

All amounts are worked out by hand. The goods are bottles, so "10 PCS" is ten of them.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from test_late_invoice_refund import PCS, effects, k, refund, sell, stock  # noqa: F401  (fixture)

I = "/api/v1/inventory"
DOCS = f"{I}/documents"


def ok(r, code=(200, 201)):
    assert r.status_code in code, r.text
    return r.json()


def line(item, qty, net, note=None):
    return {"item_id": item, "qty_micro": qty, "net_cents": net, "vat_rate_bp": 2400, **({"note_id": note} if note else {})}


def paper(who, sup, wh, no, lines, notes=None, **more):
    return who.post(DOCS, {"supplier_id": sup, "doc_type": "invoice" if notes else "delivery_note", "doc_no": no,
                           "doc_date": "2026-03-10", "warehouse_id": wh, "lines": lines,
                           **({"matches_document_ids": notes} if notes else {}), **more})


def posted(who, r):
    d = ok(r)["id"]
    ok(who.post(f"{DOCS}/{d}/post"))
    return d


@pytest.fixture
def b(k):  # noqa: F811
    k["say"] = lambda no, lines, notes=None, **more: paper(k["m"], k["sup"], k["wh"], no, lines, notes, **more)
    k["came"] = lambda no, qty, net: posted(k["m"], k["say"](no, [line(k["bottle"], qty, net)]))
    return k


def proof(k, inv):  # noqa: F811
    return ok(k["m"].get(f"{DOCS}/{inv}/stock-entries?include_cost_evidence=true"))["cost_evidence"]


def test_prices_change_and_nothing_comes_twice(b):
    n1, n2 = b["came"]("SL-1", 10 * PCS, 1_000), b["came"]("SL-2", 5 * PCS, 500)
    wait = f"{DOCS}/open-notes?supplier_id={b['sup']}"
    assert [d["doc_no"] for d in ok(b["m"].get(wait))] == ["SL-1", "SL-2"]
    inv = ok(b["say"]("KOOND-1", [line(b["bottle"], 10 * PCS, 1_300, n1), line(b["bottle"], 5 * PCS, 700, n2)], [n1, n2],
                      freight_cents=100))["id"]
    assert ok(b["m"].get(wait)) == [] and [d["doc_no"] for d in ok(b["m"].get(f"{wait}&invoice_id={inv}"))] == ["SL-1", "SL-2"]
    assert stock(b) == (15, 1_500)                                       # a draft changes nothing
    ok(b["m"].post(f"{DOCS}/{inv}/post"))
    assert stock(b) == (15, 2_100) and effects(b, inv) == ((600, 0, 0), 0)
    p = proof(b, inv)
    assert (p["status"], p["delivery_note_no"], p["received_cost_cents"], p["difference_cents"]) == ("balanced", "SL-1, SL-2", 1_500, 600)
    shown = {d["doc_no"]: d for d in ok(b["m"].get(DOCS))}
    assert shown["KOOND-1"]["linked_no"] == "SL-1, SL-2" and shown["KOOND-1"]["matches_document_ids"] == sorted([n1, n2])
    assert shown["SL-1"]["linked_no"] == shown["SL-2"]["linked_no"] == "KOOND-1"
    assert b["m"].post(f"{DOCS}/{inv}/post").status_code == 409 and stock(b) == (15, 2_100)


def test_goods_sold_out_before_the_next_note_keep_their_own_difference(b):
    n1 = b["came"]("SL-1", 10 * PCS, 1_000)
    sell(b, 10)
    n2 = b["came"]("SL-2", 10 * PCS, 1_000)
    inv = posted(b["m"], b["say"]("K", [line(b["bottle"], 10 * PCS, 1_500, n1), line(b["bottle"], 10 * PCS, 1_000, n2)], [n1, n2]))
    assert effects(b, inv) == ((0, 500, 0), 1_500) and stock(b) == (10, 1_000)       # nothing of it for the new bottles
    assert proof(b, inv)["status"] == "balanced"


def test_opposite_differences_of_goods_that_never_met_do_not_hide_each_other(b):
    n1 = b["came"]("SL-1", 10 * PCS, 1_000)
    sale = sell(b, 10)
    n2 = b["came"]("SL-2", 10 * PCS, 1_000)
    inv = posted(b["m"], b["say"]("K", [line(b["bottle"], 10 * PCS, 1_300, n1), line(b["bottle"], 10 * PCS, 700, n2)], [n1, n2]))
    assert effects(b, inv) == ((-300, 300, 0), 1_300) and proof(b, inv)["status"] == "balanced"
    refund(b, sale, 10)
    assert stock(b) == (20, 2_000)


def test_goods_that_lay_together_are_followed_together(b):
    """Followed one by one, each note would claim the ten bottles that are left."""
    n1, n2 = b["came"]("SL-1", 10 * PCS, 1_000), b["came"]("SL-2", 10 * PCS, 1_000)
    sell(b, 10)
    inv = posted(b["m"], b["say"]("K", [line(b["bottle"], 10 * PCS, 2_000, n1), line(b["bottle"], 10 * PCS, 2_000, n2)], [n1, n2]))
    assert effects(b, inv) == ((1_000, 1_000, 0), 2_000) and stock(b) == (10, 2_000)
    assert proof(b, inv)["status"] == "balanced"


def test_a_note_has_one_invoice_whichever_kind_comes_first(b):
    n = [b["came"](f"SL-{i}", 5 * PCS, 500) for i in range(3)]
    one = [line(b["bottle"], 5 * PCS, 600)]
    both = lambda x, y: [line(b["bottle"], 5 * PCS, 600, x), line(b["bottle"], 5 * PCS, 600, y)]  # noqa: E731
    first = ok(b["say"]("K-1", both(n[1], n[0]), [n[1], n[0]]))["id"]
    for x in n[:2]:
        r = b["say"]("A-1", one, [x])
        assert r.status_code == 409 and "already has an invoice" in r.text
        assert b["say"]("K-2", both(n[2], x), [n[2], x]).status_code == 409
    assert ok(b["say"]("A-2", one, [n[2]]))["matches_document_ids"] == [n[2]]       # one note: an ordinary invoice
    assert b["say"]("K-3", both(n[2], n[0]), [n[2], n[0]]).status_code == 409

    again = ok(b["say"]("K-1", both(n[0], n[1]), [n[0], n[1]], replaces_document_id=first))["id"]      # corrected
    ok(b["m"].post(f"{DOCS}/{again}/cancel"))
    old = ok(b["m"].get(f"{DOCS}/{again}"))
    assert old["status"] == "cancelled" and old["matches_document_ids"] == sorted(n[:2])                # still readable
    posted(b["m"], b["say"]("K-1", both(n[0], n[1]), [n[0], n[1]]))                                     # and the notes are free
    assert stock(b) == (15, 1_700)


def test_what_does_not_fit_is_refused_and_leaves_nothing(b):
    n1, n2 = b["came"]("SL-1", 10 * PCS, 1_000), b["came"]("SL-2", 5 * PCS, 500)
    other = ok(b["m"].post(f"{I}/suppliers", {"code": "MUU", "name": "Muu"}))["id"]
    far = posted(b["m"], paper(b["m"], other, b["wh"], "M-1", [line(b["bottle"], PCS, 100)]))
    L = lambda note, qty=5 * PCS: line(b["bottle"], qty, 600, note)  # noqa: E731
    for lines, notes in (([L(n1)], [n1, n2]), ([L(n1), L(None)], [n1, n2]), ([L(n1), L(n2), L(far)], [n1, n2]),
                         ([L(n1), L(far)], [n1, far]), ([L(n1)], [n1, n1]), ([L(n1)], [n1]), ([L(n1), L("x")], [n1, "x"])):
        assert b["say"]("K", lines, notes).status_code in (400, 409, 422), notes
    r = b["say"]("K", [L(n1), L(n2)], [n1, n2], matches_document_id=n1)
    assert r.status_code in (400, 409, 422)
    # the sum of both is right, but not note by note
    d = ok(b["say"]("K", [L(n1, 5 * PCS), L(n2, 10 * PCS)], [n1, n2]))["id"]
    r = b["m"].post(f"{DOCS}/{d}/post")
    assert r.status_code in (400, 409, 422) and "quantities differ" in r.text
    assert ok(b["m"].get(f"{DOCS}/{d}"))["status"] == "draft" and stock(b) == (16, 1_600)


def test_two_people_at_once_and_only_one_invoice_gets_the_notes(b):
    n1, n2 = b["came"]("SL-1", 5 * PCS, 500), b["came"]("SL-2", 5 * PCS, 500)
    def save(i):
        notes = [n1, n2] if i % 2 else [n2, n1]
        return b["say"](f"K-{i}", [line(b["bottle"], 5 * PCS, 600, n) for n in notes], notes).status_code
    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(save, range(4))) == [201, 409, 409, 409]
