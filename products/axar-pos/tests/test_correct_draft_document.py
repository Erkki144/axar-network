"""A draft purchase document can be corrected or cancelled (24.12).

Before: a typo in a saved draft could only be posted, and its number could not be entered again.
Now the corrected document replaces the draft in one transaction. Nothing is deleted: the old version
stays with its lines, and only a draft can change - whatever reached the stock is untouched."""

import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from axar_pos.models import AuthEvent, StockMovement, SupplierDocumentLine

from test_inventory import KG, deliver, inv, stock_of  # noqa: F401  (fixture)

DOCS = "/api/v1/inventory/documents"


def body(inv, no="A-1", qty=10 * KG, net=5000, **more):  # noqa: F811
    return {"supplier_id": inv["sup"], "doc_type": "invoice", "doc_no": no, "doc_date": "2026-03-10",
            "warehouse_id": inv["wh"], "lines": [{"item_id": inv["potato"], "qty_micro": qty, "net_cents": net,
                                                  "vat_rate_bp": 2400}], **more}


def draft(inv, **kw):  # noqa: F811
    r = inv["m"].post(DOCS, body(inv, **kw))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def listed(inv, status=None):  # noqa: F811
    r = inv["m"].get(DOCS + (f"?status={status}" if status else ""))
    return {d["id"]: d for d in r.json()}


def events(inv, name):  # noqa: F811
    with inv["app"].state.admin_engine.connect() as c:
        return [json.loads(x) for x in c.scalars(select(AuthEvent.detail).where(AuthEvent.event == name))]


def test_a_corrected_draft_keeps_its_number_and_only_the_new_one_reaches_stock(inv):  # noqa: F811
    old = draft(inv, qty=100 * KG)
    r = inv["m"].post(DOCS, body(inv, replaces_document_id=old))
    assert r.status_code == 201 and r.json()["doc_no"] == "A-1", r.text
    new = r.json()["id"]
    assert list(listed(inv)) == [new]
    gone = listed(inv, "cancelled")[old]                       # still there, lines and all
    assert (gone["doc_no"], gone["replaced_by_id"]) == ("A-1", new) and gone["lines"][0]["qty_micro"] == 100 * KG
    r = inv["m"].post(f"{DOCS}/{old}/post")
    assert (r.status_code, r.json()["error"]) == (409, "not_a_draft")
    assert inv["m"].post(f"{DOCS}/{new}/post").status_code == 200
    assert stock_of(inv, inv["potato"])["qty_micro"] == 10 * KG
    [e] = events(inv, "stock.document_corrected")
    assert (e["document"], e["doc_no"], e["now"]) == (old, "A-1", new)


def test_a_cancelled_draft_frees_its_number_and_moves_nothing(inv):  # noqa: F811
    long_no = "N" * 64
    old = draft(inv, no=long_no)
    r = inv["m"].post(f"{DOCS}/{old}/cancel")
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert listed(inv) == {} and listed(inv, "cancelled")[old]["doc_no"] == long_no
    assert events(inv, "stock.document_cancelled")[0]["doc_no"] == long_no
    again = inv["m"].post(f"{DOCS}/{old}/cancel")
    assert (again.status_code, again.json()["error"]) == (409, "not_a_draft")
    second = draft(inv, no=long_no)                            # twice over: the marks never collide
    assert inv["m"].post(f"{DOCS}/{second}/cancel").status_code == 200
    draft(inv, no=long_no)
    with inv["app"].state.admin_engine.connect() as c:
        assert c.scalar(select(StockMovement.id)) is None


def test_a_refused_correction_leaves_the_draft_as_it_was(inv):  # noqa: F811
    taken, old = draft(inv, no="B-1"), draft(inv)
    good = body(inv)["lines"][0]
    twice = [{**good, "supplier_name": "KARTUL", "remember_name": True},
             {**good, "supplier_name": "KARTUL", "remember_name": True,
              "item_id": inv["m"].post("/api/v1/inventory/items", {"sku": "X", "name": "Porgand", "kind": "ingredient",
                                                                    "uom": "kg"}).json()["id"]}]
    for more, status in (({"no": "B-1"}, 409), ({"warehouse_id": 999_999}, 404), ({"lines": twice}, 422),
                         ({"doc_type": "delivery_note"}, 422), ({"matches_document_id": taken}, 422)):
        r = inv["m"].post(DOCS, body(inv, replaces_document_id=old, **more))
        assert r.status_code == status, (more, r.text)
        now = listed(inv)
        assert set(now) == {taken, old} and now[old]["doc_no"] == "A-1" and now[old]["status"] == "draft"
    assert events(inv, "stock.document_corrected") == []


def test_a_posted_document_can_be_neither_corrected_nor_cancelled(inv):  # noqa: F811
    done = deliver(inv, doc_no="A-1", doc_type="invoice")
    for r in (inv["m"].post(DOCS, body(inv, no="A-2", replaces_document_id=done)), inv["m"].post(f"{DOCS}/{done}/cancel")):
        assert (r.status_code, r.json()["error"]) == (409, "not_a_draft")
    assert list(listed(inv)) == [done]
    assert stock_of(inv, inv["potato"])["qty_micro"] == 10 * KG


def test_a_cancelled_invoice_frees_its_delivery_note(inv):  # noqa: F811
    note = deliver(inv)
    first = draft(inv, net=5500, matches_document_id=note)
    r = inv["m"].post(DOCS, body(inv, net=5200, matches_document_id=note, replaces_document_id=first))
    assert r.status_code == 201, r.text
    assert inv["m"].post(f"{DOCS}/{r.json()['id']}/post").status_code == 200
    assert stock_of(inv, inv["potato"])["value_cents"] == 5200


def test_a_corrected_document_is_checked_again_from_the_start(inv):  # noqa: F811
    old = draft(inv, review=True)
    assert inv["m"].post(f"{DOCS}/{old}/lines/1/check", {"status": "ok"}).status_code == 200
    new = inv["m"].post(DOCS, body(inv, qty=5 * KG, review=True, replaces_document_id=old)).json()
    assert new["checked"] == 0 and inv["m"].post(f"{DOCS}/{new['id']}/post").status_code == 422
    r = inv["m"].post(f"{DOCS}/{old}/lines/1/check", {"status": "ok"})
    assert (r.status_code, r.json()["error"]) == (409, "not_a_draft")


@pytest.mark.parametrize("round_", range(4))
def test_posting_and_correcting_at_once_never_books_both(inv, round_):  # noqa: F811
    old = draft(inv, qty=100 * KG)
    jobs = [lambda: inv["m"].post(f"{DOCS}/{old}/post"),
            lambda: inv["m"].post(DOCS, body(inv, replaces_document_id=old)),
            lambda: inv["m"].post(DOCS, body(inv, qty=7 * KG, replaces_document_id=old))]
    with ThreadPoolExecutor(3) as pool:
        codes = [f.result().status_code for f in [pool.submit(j) for j in jobs]]
    assert sorted(codes)[1:] == [409, 409] and sorted(codes)[0] in (200, 201), codes
    with inv["app"].state.admin_engine.connect() as c:
        moved = c.scalars(select(StockMovement.qty_micro)).all()
        assert moved == ([100 * KG] if codes[0] == 200 else [])
        assert len(c.scalars(select(SupplierDocumentLine.id)).all()) == (1 if codes[0] == 200 else 2)
    assert len(listed(inv)) == 1
