"""PRODUCT CORE S2: a delivery received line by line. SQLite and PostgreSQL (AXAR_TEST_PG).

Worked out by hand from the rules (not read from the code):
- paper: 4 bags x 25 kg potatoes = 100 kg for 200.00 EUR net; 10 l milk for 10.00 EUR; freight 10.00 EUR.
- 3 bags arrive: short, 75 kg, value at the paper unit price = 200.00 x 75/100 = 150.00 EUR.
- freight follows what arrived (net 150.00 + 10.00 = 160.00): potato 10.00 x 150/160 = 9.375 -> 9.37
  + the leftover cent (largest remainder, tie -> first line) = 9.38; milk 0.62. Sum 10.00 exactly.
- stock: potato 75 kg / 159.38 EUR, milk 10 l / 10.62 EUR. Claim: -25 kg, -50.00 EUR.
"""

from __future__ import annotations

import json
import os

import pytest
from sqlalchemy import select, text

from axar_pos.models import AuthEvent, ReceivingCheck, StockMovement
from test_inventory import KG, inv  # noqa: F401  (inv is a fixture)

L = 1_000_000  # one litre in micro units


@pytest.fixture
def rc(inv):
    m = inv["m"]
    milk = m.post("/api/v1/inventory/items", {"sku": "MILK", "name": "Piim", "kind": "ingredient",
                                              "uom": "l"}).json()["id"]
    bag = m.post(f"/api/v1/inventory/items/{inv['potato']}/packs",
                 {"name": "Kott 25 kg", "qty_micro": 25 * KG}).json()["id"]
    return {**inv, "milk": milk, "bag": bag}


def note(rc, review=True, freight=1000, doc_no="SL-S2", extra=()):
    r = rc["m"].post("/api/v1/inventory/documents", {
        "supplier_id": rc["sup"], "doc_type": "delivery_note", "doc_no": doc_no, "doc_date": "2026-03-10",
        "warehouse_id": rc["wh"], "freight_cents": freight, "review": review, "lines": [
            {"item_id": rc["potato"], "pack_id": rc["bag"], "pack_count": 4, "net_cents": 20_000, "vat_rate_bp": 2400},
            {"item_id": rc["milk"], "qty_micro": 10 * L, "net_cents": 1_000, "vat_rate_bp": 2400}, *extra]})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def check(rc, d, line, **body):
    return rc["m"].post(f"/api/v1/inventory/documents/{d}/lines/{line}/check", body)


def post(rc, d):
    return rc["m"].post(f"/api/v1/inventory/documents/{d}/post")


def stock(rc, item):
    return next(((x["qty_micro"], x["value_cents"]) for x in rc["m"].get("/api/v1/inventory/stock").json()
                 if x["item_id"] == item), (0, 0))


def test_a_short_line_books_what_arrived_and_shows_the_claim(rc):
    d = note(rc)
    r = check(rc, d, 1, status="short", received_pack_count=3)
    assert r.status_code == 200, r.text
    assert (r.json()["received_qty_micro"], r.json()["received_net_cents"]) == (75 * KG, 15_000)
    assert check(rc, d, 2, status="ok").status_code == 200
    out = post(rc, d)
    assert out.status_code == 200, out.text
    assert stock(rc, rc["potato"]) == (75 * KG, 15_938)
    assert stock(rc, rc["milk"]) == (10 * L, 1_062)
    doc = out.json()
    assert doc["lines"][0]["difference"] == {"qty_micro": -25 * KG, "net_cents": -5_000}
    assert doc["lines"][1]["difference"] is None
    assert (doc["lines"][0]["qty_micro"], doc["lines"][0]["net_cents"]) == (100 * KG, 20_000)   # the paper stays


def test_posting_waits_until_every_line_is_checked(rc):
    d = note(rc)
    check(rc, d, 1, status="ok")
    r = post(rc, d)
    assert r.status_code == 422 and "1 of 2" in r.json()["message"]
    assert stock(rc, rc["potato"]) == (0, 0)
    got = rc["m"].get(f"/api/v1/inventory/documents/{d}").json()
    assert (got["status"], got["checked"]) == ("draft", 1)                 # still a draft, nothing moved


def test_a_changed_mind_is_a_new_row_the_newest_counts_and_both_are_audited(rc):
    d = note(rc)
    check(rc, d, 1, status="short", received_pack_count=3)
    check(rc, d, 1, status="ok")
    check(rc, d, 2, status="ok")
    post(rc, d)
    assert stock(rc, rc["potato"])[0] == 100 * KG
    with rc["app"].state.session_factory() as s:
        rows = [c.status for c in s.scalars(select(ReceivingCheck).where(ReceivingCheck.line_no == 1)
                                            .order_by(ReceivingCheck.id))]
        ev = [json.loads(e.detail) for e in s.scalars(select(AuthEvent).where(AuthEvent.event == "stock.line_checked")
                                                      .order_by(AuthEvent.id))]
    assert rows == ["short", "ok"]
    assert [(e["line"], e["now"]["status"], (e["was"] or {}).get("status")) for e in ev] == [
        (1, "short", None), (1, "ok", "short"), (2, "ok", None)]


def test_nothing_arrived_moves_nothing_and_freight_follows_what_did(rc):
    d = note(rc)
    assert check(rc, d, 1, status="short", received_qty_micro=0).json()["received_net_cents"] == 0
    check(rc, d, 2, status="ok")
    assert post(rc, d).status_code == 200
    assert stock(rc, rc["potato"]) == (0, 0)
    assert stock(rc, rc["milk"]) == (10 * L, 2_000)            # all 10.00 freight on what arrived
    with rc["app"].state.session_factory() as s:                # no zero "receipt" row for the missing line
        moved = [(m.item_id, m.ref_line) for m in s.scalars(select(StockMovement).where(
            StockMovement.ref_type == "supplier_document", StockMovement.ref_id == d))]
    assert moved == [(rc["milk"], 2)]


def test_freight_with_nothing_arriving_at_all_is_refused(rc):
    d = note(rc)
    check(rc, d, 1, status="short", received_qty_micro=0)
    check(rc, d, 2, status="short", received_qty_micro=0)
    r = post(rc, d)
    assert r.status_code == 422 and "freight" in r.json()["message"]


def test_extra_and_an_explicit_value(rc):
    d = note(rc, freight=0)
    assert check(rc, d, 1, status="extra", received_pack_count=5).json()["received_net_cents"] == 25_000
    assert check(rc, d, 2, status="short", received_qty_micro=8 * L, received_net_cents=900).status_code == 200
    post(rc, d)
    assert stock(rc, rc["potato"]) == (125 * KG, 25_000)
    assert stock(rc, rc["milk"]) == (8 * L, 900)


@pytest.mark.parametrize("body, why", [
    ({"status": "ok", "received_qty_micro": 1}, "exactly the paper"),
    ({"status": "short"}, "how much actually arrived"),
    ({"status": "short", "received_qty_micro": 100 * KG}, "less than the paper"),
    ({"status": "extra", "received_qty_micro": 100 * KG}, "more than the paper"),
    ({"status": "damaged", "received_qty_micro": KG}, "what is damaged"),
    ({"status": "damaged", "received_qty_micro": KG, "note": "   "}, "what is damaged"),
    ({"status": "short", "received_qty_micro": 0, "received_net_cents": 5}, "nothing arrived"),
    ({"status": "short", "received_qty_micro": KG, "received_pack_count": 1}, "not both"),
])
def test_a_check_that_does_not_fit_its_status_is_refused(rc, body, why):
    d = note(rc)
    r = check(rc, d, 1, **body)
    assert r.status_code == 422 and why in r.json()["message"], r.text


def test_packs_only_on_a_pack_line(rc):
    d = note(rc)
    r = check(rc, d, 2, status="short", received_pack_count=1)
    assert r.status_code == 422 and "not bought in packs" in r.json()["message"]


def test_damaged_with_a_note_is_kept_for_the_claim(rc):
    d = note(rc)
    r = check(rc, d, 1, status="damaged", received_pack_count=3, note="1 kott lõhki, märg")
    assert r.status_code == 200 and r.json()["note"] == "1 kott lõhki, märg"


def test_only_a_draft_document_received_line_by_line_can_be_checked(rc):
    plain = note(rc, review=False, doc_no="PLAIN")
    r = check(rc, plain, 1, status="ok")
    assert r.status_code == 422 and "not received line by line" in r.json()["message"]
    d = note(rc)
    check(rc, d, 1, status="ok")
    check(rc, d, 2, status="ok")
    post(rc, d)
    r = check(rc, d, 1, status="short", received_qty_micro=0)
    assert r.status_code == 422 and "posted" in r.json()["message"]
    assert post(rc, d).status_code == 409                         # and never twice
    assert check(rc, note(rc, doc_no="OTHER"), 9, status="ok").status_code == 404


def test_a_plain_document_is_unchanged(rc):
    d = note(rc, review=False, freight=0, doc_no="PLAIN")
    assert post(rc, d).status_code == 200
    assert stock(rc, rc["potato"]) == (100 * KG, 20_000)
    assert "check" not in rc["m"].get(f"/api/v1/inventory/documents/{d}").json()["lines"][0]


def test_a_return_is_limited_by_what_arrived_not_by_the_paper(rc):
    d = note(rc, freight=0)
    check(rc, d, 1, status="short", received_pack_count=3)
    check(rc, d, 2, status="ok")
    post(rc, d)
    m = rc["m"]
    r = m.post(f"/api/v1/inventory/documents/{d}/returns", {"item_id": rc["potato"], "qty_micro": 80 * KG,
                                                             "return_no": "R1"})
    assert r.status_code == 422 and "more than was received" in r.json()["message"]
    assert m.post(f"/api/v1/inventory/documents/{d}/returns", {"item_id": rc["potato"], "qty_micro": 75 * KG,
                                                                "return_no": "R2"}).status_code == 201


@pytest.mark.parametrize("billed, ok", [("paper", False), ("arrived", True)])
def test_the_invoice_follows_what_arrived(rc, billed, ok):
    d = note(rc, freight=0)
    check(rc, d, 1, status="short", received_pack_count=3)
    check(rc, d, 2, status="ok")
    post(rc, d)

    def invoice(no, qty, net):
        return rc["m"].post("/api/v1/inventory/documents", {
            "supplier_id": rc["sup"], "doc_type": "invoice", "doc_no": no, "doc_date": "2026-03-11",
            "warehouse_id": rc["wh"], "freight_cents": 0, "matches_document_id": d, "lines": [
                {"item_id": rc["potato"], "qty_micro": qty, "net_cents": net, "vat_rate_bp": 2400},
                {"item_id": rc["milk"], "qty_micro": 10 * L, "net_cents": 1_000, "vat_rate_bp": 2400}]}).json()["id"]

    if not ok:  # the supplier bills the paper: refused (no credit-note flow yet - see PRODUCT_CORE.md)
        r = post(rc, invoice("A-1", 100 * KG, 20_000))
        assert r.status_code == 422 and "differ from the delivery note" in r.json()["message"]
        assert stock(rc, rc["potato"]) == (75 * KG, 15_000)
    else:       # billed for what arrived, 7.50 dearer: the price difference lands on stock
        assert post(rc, invoice("A-2", 75 * KG, 15_750)).status_code == 200
        assert stock(rc, rc["potato"]) == (75 * KG, 15_750)


@pytest.mark.parametrize("milk_billed, ok", [(None, True), (10 * L, False), (1 * L, False)])
def test_an_item_that_never_arrived_is_not_billed_and_its_claim_stays(rc, milk_billed, ok):
    """PRIME 17:21: 75 kg potatoes arrived, no milk at all. An invoice for the potatoes alone posts
    (quantities are not booked twice); any milk on the invoice is refused; the milk claim stays."""
    d = note(rc, freight=0)
    check(rc, d, 1, status="short", received_pack_count=3)
    check(rc, d, 2, status="short", received_qty_micro=0)
    assert post(rc, d).status_code == 200
    lines = [{"item_id": rc["potato"], "qty_micro": 75 * KG, "net_cents": 15_000, "vat_rate_bp": 2400}]
    if milk_billed:
        lines.append({"item_id": rc["milk"], "qty_micro": milk_billed, "net_cents": 100, "vat_rate_bp": 2400})
    inv_id = rc["m"].post("/api/v1/inventory/documents", {
        "supplier_id": rc["sup"], "doc_type": "invoice", "doc_no": "A-0", "doc_date": "2026-03-11",
        "warehouse_id": rc["wh"], "freight_cents": 0, "matches_document_id": d, "lines": lines}).json()["id"]
    r = post(rc, inv_id)
    if ok:
        assert r.status_code == 200, r.text
    else:
        assert r.status_code == 422 and "differ from the delivery note" in r.json()["message"]
    assert stock(rc, rc["potato"]) == (75 * KG, 15_000)        # booked once, same price: no adjustment
    assert stock(rc, rc["milk"]) == (0, 0)
    claim = rc["m"].get(f"/api/v1/inventory/documents/{d}").json()["lines"]
    assert [x["difference"] for x in claim] == [{"qty_micro": -25 * KG, "net_cents": -5_000},
                                               {"qty_micro": -10 * L, "net_cents": -1_000}]


def test_an_invoice_for_a_delivery_note_cannot_itself_be_received_line_by_line(rc):
    d = note(rc, review=False, freight=0, doc_no="PLAIN")
    r = rc["m"].post("/api/v1/inventory/documents", {
        "supplier_id": rc["sup"], "doc_type": "invoice", "doc_no": "A-9", "doc_date": "2026-03-11",
        "warehouse_id": rc["wh"], "freight_cents": 0, "matches_document_id": d, "review": True,
        "lines": [{"item_id": rc["potato"], "qty_micro": 100 * KG, "net_cents": 1, "vat_rate_bp": 0}]})
    assert r.status_code == 422 and "only adjusts prices" in r.json()["message"]


def test_stock_reconciles_after_checked_receipts(rc):
    d = note(rc)
    check(rc, d, 1, status="short", received_pack_count=3)
    check(rc, d, 2, status="extra", received_qty_micro=12 * L)
    post(rc, d)
    assert rc["m"].get("/api/v1/inventory/reconciliation").json()["ok"] is True


def test_another_tenant_cannot_check_or_see(rc, b):
    d = note(rc)
    mb = b.as_role("manager")
    assert mb.post(f"/api/v1/inventory/documents/{d}/lines/1/check", {"status": "ok"}).status_code == 404
    assert mb.get(f"/api/v1/inventory/documents/{d}").status_code == 404


def test_the_database_refuses_value_without_goods_and_unknown_statuses(rc):
    from datetime import datetime, timezone

    from sqlalchemy.exc import IntegrityError

    d = note(rc)
    now = datetime(2026, 3, 10, tzinfo=timezone.utc)
    for bad in ({"status": "ok", "received_qty_micro": 0, "received_net_cents": 1},
                {"status": "lost", "received_qty_micro": 1, "received_net_cents": 1},
                {"status": "ok", "received_qty_micro": -1, "received_net_cents": 0}):
        with rc["app"].state.session_factory() as s:
            s.add(ReceivingCheck(tenant_id="t-a", document_id=d, line_no=1, checked_by="x", checked_at=now, **bad))
            with pytest.raises(IntegrityError):
                s.commit()


@pytest.mark.skipif(not os.environ.get("AXAR_TEST_PG"), reason="PostgreSQL only (set AXAR_TEST_PG)")
def test_the_app_role_cannot_rewrite_a_check_or_the_paper_line(rc):
    from sqlalchemy.exc import ProgrammingError

    from test_postgres import app_conn

    d = note(rc)
    check(rc, d, 1, status="ok")
    for sql in ("UPDATE receiving_checks SET received_qty_micro = 1", "DELETE FROM receiving_checks",
                "UPDATE supplier_document_lines SET qty_micro = 1"):
        with app_conn(rc["app"], "t-a") as c:
            with pytest.raises(ProgrammingError, match="permission denied"):
                c.execute(text(sql))
