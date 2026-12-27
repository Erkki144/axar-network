"""Late invoice: exact document conservation, duplicate claim protection and office readback."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError

from axar_pos import inventory
from axar_pos.db import bind_tenant
from axar_pos.models import SupplierDocument, StockMovement
from test_inventory import inv, deliver, recipe, run_worker, recon, stock_of, KG  # noqa: F401


def data(inv, note, number, doc_type="invoice"):
    return {"supplier_id": inv["sup"], "doc_type": doc_type, "doc_no": number, "doc_date": "2026-03-10",
            "warehouse_id": inv["wh"], "freight_cents": 0, "matches_document_id": note,
            "lines": [{"item_id": inv["potato"], "qty_micro": 10 * KG, "net_cents": 5500, "vat_rate_bp": 2400}]}


def evidence(inv, invoice):
    r = inv["m"].get(f"/api/v1/inventory/documents/{invoice}/stock-entries?include_cost_evidence=true")
    assert r.status_code == 200, r.text
    return r.json()["cost_evidence"]


def test_parallel_invoice_numbers_can_claim_note_only_once(inv):
    note = deliver(inv)
    start = Barrier(4)
    def create(i):
        start.wait(timeout=10)
        return inv["m"].post("/api/v1/inventory/documents", data(inv, note, f"AR-{i}"))
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(create, range(4)))
    assert sorted(x.status_code for x in results) == [201, 409, 409, 409]
    accepted = next(x.json()["id"] for x in results if x.status_code == 201)
    assert evidence(inv, accepted) == {"status": "pending"}
    assert inv["m"].post(f"/api/v1/inventory/documents/{accepted}/post").status_code == 200
    assert evidence(inv, accepted)["difference_cents"] == 500
    assert stock_of(inv, inv["potato"])["value_cents"] == 5500
    assert len([x for x in inv["m"].get("/api/v1/inventory/documents").json()
                if x["matches_document_id"] == note]) == 1


def test_postgres_invoice_claim_must_lock_the_delivery_note(inv, settings, clock):
    if not settings.database_url.startswith("postgresql"):
        pytest.skip("PostgreSQL row-lock regression")
    note = deliver(inv)
    factory = inv["app"].state.request_factory
    with factory.begin() as owner:
        bind_tenant(owner, "t-a")
        owner.scalar(select(SupplierDocument).where(SupplierDocument.id == note).with_for_update())
        with factory() as contender:
            bind_tenant(contender, "t-a")
            contender.execute(text("SET LOCAL lock_timeout = '300ms'"))
            with pytest.raises(OperationalError) as caught:
                inventory.create_document(contender, "t-a", supplier_id=inv["sup"], doc_type="invoice",
                    doc_no="RACE", doc_date=clock().date(), warehouse_id=inv["wh"], freight_cents=0,
                    actor="test", now=clock(), matches_document_id=note,
                    lines=[inventory.DocLine(item_id=inv["potato"], qty_micro=10 * KG, net_cents=5500,
                                            vat_rate_bp=2400)])
            assert caught.value.orig.sqlstate == "55P03"
            contender.rollback()
    # Once the first transaction releases the lock, the valid request works.
    assert inv["m"].post("/api/v1/inventory/documents", data(inv, note, "RACE")).status_code == 201


def test_delivery_note_cannot_claim_another_delivery_note(inv):
    note = deliver(inv)
    r = inv["m"].post("/api/v1/inventory/documents", data(inv, note, "SL-BAD", "delivery_note"))
    assert r.status_code == 422, r.text
    assert stock_of(inv, inv["potato"])["qty_micro"] == 10 * KG


def test_legacy_conflicting_links_stop_before_any_revaluation(inv):
    note = deliver(inv)
    r = inv["m"].post("/api/v1/inventory/documents", data(inv, note, "AR-1"))
    first = r.json()["id"]
    # Recreate a former race's second draft in the isolated test owner session.
    with inv["app"].state.session_factory.begin() as s:
        # The new index rejects this in current databases. Drop it only in this
        # disposable database to exercise a legacy-schema application's guard.
        s.execute(text("DROP INDEX uq_supplier_document_note_link"))
        old = s.get(SupplierDocument, first)
        s.add(SupplierDocument(id="legacy-duplicate", tenant_id=old.tenant_id, supplier_id=old.supplier_id,
            doc_type="invoice", doc_no="AR-2", doc_date=old.doc_date, warehouse_id=old.warehouse_id,
            matches_document_id=note, status="draft", created_by=old.created_by, created_at=old.created_at))
    r = inv["m"].post(f"/api/v1/inventory/documents/{first}/post")
    assert r.status_code == 409, r.text
    assert stock_of(inv, inv["potato"])["value_cents"] == 5000
    assert evidence(inv, first) == {"status": "pending"}


def test_literal_cost_proof_and_scope(a, b, inv):
    note = deliver(inv)
    recipe(inv)
    a.open_drawer()
    assert a.sell([("SUPP", 20)], 24800).status_code == 201
    run_worker(inv)
    invoice = deliver(inv, doc_no="ARVE-77", net=5500, doc_type="invoice", matches=note)
    p = evidence(inv, invoice)
    assert (p["status"], p["received_cost_cents"], p["invoiced_cost_cents"], p["difference_cents"],
            p["stock_cents"], p["cogs_cents"], p["open_cents"], p["open_count"]) == (
                "balanced", 5000, 5500, 500, 300, 200, 0, 0)
    assert p["delivery_note_id"] == note
    assert recon(inv)["cogs_cents"] == 2200
    path = f"/api/v1/inventory/documents/{invoice}/stock-entries?include_cost_evidence=true"
    assert b.as_role("manager").get(path).status_code == 404
    # A balanced looking total isn't enough without the per-sale COGS shares.
    with inv["app"].state.session_factory.begin() as s:
        s.execute(text("UPDATE late_cost_shares SET amount_cents=amount_cents+1 WHERE document_id=:id"), {"id": invoice})
    assert evidence(inv, invoice) == {"status": "held", "reason": "cogs_shares"}


def test_missing_adjustment_does_not_read_as_zero(inv):
    note = deliver(inv)
    invoice = deliver(inv, doc_no="ARVE-77", net=5500, doc_type="invoice", matches=note)
    with inv["app"].state.session_factory.begin() as s:
        s.execute(text("DELETE FROM stock_movements WHERE ref_id=:id AND kind='invoice_adjustment'"), {"id": invoice})
    assert evidence(inv, invoice) == {"status": "held", "reason": "sum"}


def test_true_zero_difference_is_proven(inv):
    note = deliver(inv)
    invoice = deliver(inv, doc_no="ARVE-77", net=5000, doc_type="invoice", matches=note)
    p = evidence(inv, invoice)
    assert (p["status"], p["difference_cents"], p["stock_cents"], p["cogs_cents"]) == ("balanced", 0, 0, 0)


def test_opposing_open_variances_never_hide_each_other(inv):
    manager = inv["m"]
    second = manager.post("/api/v1/inventory/items", {"sku": "OTHER", "name": "Other", "kind": "resale",
                                                       "uom": "pcs"}).json()["id"]
    note = deliver(inv, qty=5 * KG, net=500, extra_lines=[{"item_id": second, "qty_micro": 5 * KG,
                                                          "net_cents": 500, "vat_rate_bp": 2400}])
    for n, item in enumerate((inv["potato"], second)):
        ret = manager.post(f"/api/v1/inventory/documents/{note}/returns",
                            {"item_id": item, "qty_micro": 2 * KG, "return_no": f"RET-{n}"})
        assert ret.status_code == 201, ret.text
    invoice = deliver(inv, doc_no="ARVE-77", qty=5 * KG, net=1000, doc_type="invoice", matches=note,
        extra_lines=[{"item_id": second, "qty_micro": 5 * KG, "net_cents": 0, "vat_rate_bp": 2400}])
    p = evidence(inv, invoice)
    assert (p["status"], p["difference_cents"], p["stock_cents"], p["cogs_cents"],
            p["open_cents"], p["open_count"]) == ("balanced_open", 0, 0, 0, 0, 2)
    report = manager.get("/api/v1/admin/reconciliation").json()
    check = next(c for c in report["checks"] if c["check"] == "R10.stock_ledger")
    assert report["ok"] and not report["complete"] and check["status"] == "warning"
    assert check["pending"] == [{"purchase_invoice": invoice, "doc_no": "ARVE-77",
                                "reason": "unresolved_purchase_variance", "open_cents": 0, "open_count": 2}]
    # Losing +€2 and −€2 does not change any net total. It must still be held.
    with inv["app"].state.session_factory.begin() as s:
        s.execute(text("DELETE FROM price_variances WHERE document_id=:id"), {"id": invoice})
    # Depending on sequence ordering the missing IDs also expose the corruption.
    assert evidence(inv, invoice)["status"] == "held"
    with inv["app"].state.session_factory.begin() as s:
        s.execute(text("DELETE FROM stock_movements WHERE ref_id=:id"), {"id": invoice})
    assert evidence(inv, invoice) == {"status": "held", "reason": "offsetting_rows"}
    report = manager.get("/api/v1/admin/reconciliation").json()
    check = next(c for c in report["checks"] if c["check"] == "R10.stock_ledger")
    assert not report["ok"] and check["status"] == "fail"
    assert {"purchase_invoice": invoice, "doc_no": "ARVE-77", "reason": "offsetting_rows"} in check["problems"]



def test_zero_net_with_freight_is_not_silently_discarded(inv):
    note = deliver(inv)
    body = data(inv, note, "AR-FREIGHT")
    body["lines"][0]["net_cents"] = 0
    body["freight_cents"] = 500
    r = inv["m"].post("/api/v1/inventory/documents", body)
    assert r.status_code == 201
    invoice = r.json()["id"]
    posted = inv["m"].post(f"/api/v1/inventory/documents/{invoice}/post")
    assert posted.status_code == 422 and "freight" in posted.text
    assert evidence(inv, invoice) == {"status": "pending"}
    assert stock_of(inv, inv["potato"])["value_cents"] == 5000
