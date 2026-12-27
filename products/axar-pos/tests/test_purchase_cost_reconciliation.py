"""One tenant-wide control cannot go green on incomplete source postings."""

from sqlalchemy import event, select, text

from axar_pos import purchase_cost_evidence
from axar_pos.db import bind_tenant
from axar_pos.models import StockMovement
from test_inventory import inv, deliver, recipe, run_worker, KG  # noqa: F401
from test_purchase_cost_evidence import evidence, data

R10 = "R10.stock_ledger"


def finding(inv):
    report = inv["m"].get("/api/v1/admin/reconciliation").json()
    return report, next(c for c in report["checks"] if c["check"] == R10)


def test_matching_stock_balance_cannot_hide_missing_invoice_adjustment(inv):
    note = deliver(inv)
    invoice = deliver(inv, doc_no="ARVE-77", net=5500, doc_type="invoice", matches=note)
    report, check = finding(inv)
    assert check["status"] == "ok" and report["ok"]
    # Delete the adjustment AND change the balance so the old R10 arithmetic
    # still agrees perfectly. Source document cost nevertheless proves the loss.
    with inv["app"].state.session_factory.begin() as s:
        s.execute(text("DELETE FROM stock_movements WHERE ref_id=:r AND kind='invoice_adjustment'"), {"r": invoice})
        s.execute(text("UPDATE stock_balances SET value_cents=value_cents-500 WHERE item_id=:i"), {"i": inv["potato"]})
    r = inv["m"].get("/api/v1/inventory/reconciliation").json()
    assert not r["ok"] and r["mismatches"] == [
        {"purchase_invoice": invoice, "doc_no": "ARVE-77", "reason": "sum"}]
    report, check = finding(inv)
    assert not report["ok"] and not report["complete"]
    assert check["status"] == "fail" and check["problems"] == r["mismatches"]


def test_open_variance_is_visible_in_global_reconciliation(inv):
    note = deliver(inv)
    assert inv["m"].post(f"/api/v1/inventory/documents/{note}/returns",
        {"item_id": inv["potato"], "qty_micro": 2 * KG, "return_no": "RET-1"}).status_code == 201
    invoice = deliver(inv, doc_no="ARVE-77", net=6000, doc_type="invoice", matches=note)
    r = inv["m"].get("/api/v1/inventory/reconciliation").json()
    assert r["ok"] and r["purchase_cost_evidence"]["open"] == [
        {"purchase_invoice": invoice, "doc_no": "ARVE-77", "reason": "unresolved_purchase_variance",
         "open_cents": 200, "open_count": 1}]
    report, check = finding(inv)
    assert report["ok"] and not report["complete"] and check["status"] == "warning"
    assert check["pending"] == r["purchase_cost_evidence"]["open"]
    # Removing a variance should change warning to fail without moving stock.
    with inv["app"].state.session_factory.begin() as s:
        s.execute(text("DELETE FROM price_variances WHERE document_id=:r"), {"r": invoice})
    assert finding(inv)[1]["status"] == "fail"


def test_original_cogs_share_is_checked_in_global_report(a, inv):
    note = deliver(inv)
    recipe(inv)
    a.open_drawer()
    assert a.sell([("SUPP", 20)], 24800).status_code == 201
    run_worker(inv)
    invoice = deliver(inv, doc_no="ARVE-77", net=5500, doc_type="invoice", matches=note)
    assert finding(inv)[1]["status"] == "ok"
    with inv["app"].state.session_factory.begin() as s:
        s.execute(text("UPDATE late_cost_shares SET amount_cents=amount_cents+1 WHERE document_id=:id"), {"id": invoice})
    report, check = finding(inv)
    assert not report["ok"] and check["status"] == "fail"
    assert check["problems"] == [{"purchase_invoice": invoice, "doc_no": "ARVE-77", "reason": "cogs_shares"}]


def test_draft_is_not_a_posting_and_orphan_is_a_problem(inv):
    note = deliver(inv)
    r = inv["m"].post("/api/v1/inventory/documents", data(inv, note, "DRAFT"))
    assert r.status_code == 201
    assert finding(inv)[1]["status"] == "ok"
    draft = r.json()["id"]
    with inv["app"].state.session_factory.begin() as s:
        # A corrupt adjustment exists on an unposted invoice; zero value means
        # the previous aggregate stock check also stays green.
        receipt = s.scalar(select(StockMovement).where(StockMovement.ref_id == note))
        s.add(StockMovement(tenant_id=receipt.tenant_id, kind="invoice_adjustment", item_id=receipt.item_id,
              warehouse_id=receipt.warehouse_id, qty_micro=0, value_cents=0, cogs_cents=0,
              ref_type="supplier_document", ref_id=draft, ref_line=0,
              business_date=receipt.business_date, created_at=receipt.created_at))
    report, check = finding(inv)
    assert not report["ok"] and check["status"] == "fail"
    assert check["problems"] == [{"purchase_invoice": draft, "kind": "invoice_adjustment",
                                  "reason": "orphan_purchase_adjustment"}]


def test_batch_proof_does_not_query_per_invoice(inv, monkeypatch):
    # Exercise multiple real API-posted documents, including a batch boundary.
    for i in range(12):
        note = deliver(inv, doc_no=f"SL-{i}", qty=KG, net=100)
        invoice = deliver(inv, doc_no=f"INV-{i}", qty=KG, net=100, doc_type="invoice", matches=note)
        assert evidence(inv, invoice)["status"] == "balanced"
    app = inv["app"]
    with app.state.request_factory() as s:
        bind_tenant(s, "t-a")
        engine = s.get_bind()
        statements = []
        def capture(conn, cursor, statement, params, context, many):
            if statement.lstrip().upper().startswith("SELECT"):
                statements.append(statement)
        event.listen(engine, "before_cursor_execute", capture)
        try:
            result = purchase_cost_evidence.inspect_all(s, "t-a")
            assert result == {"checked": 12, "held": [], "open": []}
            assert len(statements) <= 16, statements
            statements.clear()
            monkeypatch.setattr(purchase_cost_evidence, "BATCH", 5)
            assert purchase_cost_evidence.inspect_all(s, "t-a") == result
            assert len(statements) <= 38, statements
            # Explicit tenant binding: other company sees no purchase evidence.
            bind_tenant(s, "t-b")
            assert purchase_cost_evidence.inspect_all(s, "t-b") == {"checked": 0, "held": [], "open": []}
        finally:
            event.remove(engine, "before_cursor_execute", capture)
