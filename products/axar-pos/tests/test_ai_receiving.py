"""Use the real existing receiving route, not a second stock ledger."""
import copy
import hashlib

import pytest

from test_inventory import inv, KG  # noqa:F401
from test_people_admin import people  # noqa:F401
from test_receiving_checks import stock


def extraction(inv):
    return {"source_sha256": hashlib.sha256(b"synthetic delivery note").hexdigest(),
            "supplier_id": inv["sup"], "warehouse_id": inv["wh"], "doc_type": "delivery_note",
            "doc_no": "OCR-SYNTHETIC", "doc_date": "2026-03-10", "paper_net_cents": 5000,
            "freight_cents": 0, "lines": [{"source_text": "Kartul 10000 g 50,00 24%",
                "name": "Kartul", "code": None, "barcode": None, "quantity": "10000",
                "unit": "g", "net_cents": 5000, "vat_rate_bp": 2400}]}


def preview(owner, e):
    r = owner.post("/api/v1/admin/ai/receiving/preview", e)
    assert r.status_code == 200, r.text
    return r.json()


def preparation(owner, e, p, item):
    return owner.post("/api/v1/admin/ai/receiving/prepare", {
        "extraction": e, "preview_hash": p["preview_hash"], "document_confirmed": True,
        "choices": [{"line_no": 1, "item_id": item, "confirmed": True, "vat_recoverable": True}]})


def test_review_does_not_post_or_learn_then_existing_receiving_checks(inv, people):
    owner = people[0]
    e = extraction(inv)
    p = preview(owner, e)
    assert p["issues"] == [] and p["rows"][0]["confirmed"] is False
    assert p["rows"][0]["base_quantity"] == {"uom":"kg","qty_micro":10*KG}
    prepared = preparation(owner,e,p,inv["potato"])
    assert prepared.status_code == 200, prepared.text
    draft = prepared.json()["draft"]
    assert draft["review"] and not draft["lines"][0]["remember_name"]
    assert stock(inv,inv["potato"]) == (0,0)
    response = owner.post("/api/v1/inventory/documents",draft)
    assert response.status_code == 201,response.text
    d = response.json()["id"]
    assert stock(inv,inv["potato"]) == (0,0)
    assert owner.post(f"/api/v1/inventory/documents/{d}/post").status_code == 422
    assert owner.post(f"/api/v1/inventory/documents/{d}/lines/1/check",{"status":"ok"}).status_code == 200
    assert owner.post(f"/api/v1/inventory/documents/{d}/post").status_code == 200
    assert stock(inv,inv["potato"]) == (10*KG,5000)
    assert owner.post("/api/v1/inventory/documents",draft).status_code in (409,422)
    assert stock(inv,inv["potato"]) == (10*KG,5000)


@pytest.mark.parametrize("field,value",[
    ("quantity","1e4"),("quantity","0"),("quantity","0.000001"),("unit","box"),
    ("vat_rate_bp",None),("net_cents",None),("net_cents",5001)])
def test_bad_or_unknown_data_never_prepares(inv,people,field,value):
    owner=people[0]
    e=extraction(inv);e["lines"][0][field]=value
    p=preview(owner,e)
    assert preparation(owner,e,p,inv["potato"]).status_code==422
    assert stock(inv,inv["potato"])==(0,0)


def test_stale_preview_and_manager_are_refused(inv,people):
    owner=people[0];e=extraction(inv)
    p=preview(owner,e)
    later=copy.deepcopy(e);later["lines"][0]["quantity"]="12000"
    assert preparation(owner,later,p,inv["potato"]).status_code==422
    assert inv["m"].post("/api/v1/admin/ai/receiving/preview",e).status_code==403


def test_invoice_held_and_no_implicit_confirmation(inv,people):
    owner=people[0];e=extraction(inv);e["doc_type"]="invoice"
    p=preview(owner,e)
    assert "invoice_requires_existing_receipt_reconciliation" in p["issues"]
    assert preparation(owner,e,p,inv["potato"]).status_code==422
    e["doc_type"]="delivery_note";p=preview(owner,e)
    payload={"extraction":e,"preview_hash":p["preview_hash"],"document_confirmed":True,
             "choices":[{"line_no":1,"item_id":inv["potato"],"confirmed":False,"vat_recoverable":True}]}
    assert owner.post("/api/v1/admin/ai/receiving/prepare",payload).status_code==422
    payload["choices"][0]["confirmed"]=1
    assert owner.post("/api/v1/admin/ai/receiving/prepare",payload).status_code==422
    assert stock(inv,inv["potato"])==(0,0)


def test_receipt_units_history_finance_and_ai_all_reconcile(a,inv,people):
    """Trace actual committed rows across fresh sessions, not only UI totals."""
    import json
    from sqlalchemy import select
    from axar_pos.models import AuthEvent, ExportQueue, Item, ReceivingCheck, StockMovement, SupplierDocument, SupplierDocumentLine
    from test_inventory import recipe, run_worker, GROSS_10_NET, recon
    from test_ai_read_workflow import read
    owner=people[0]
    e=extraction(inv);p=preview(owner,e)
    draft=preparation(owner,e,p,inv["potato"]).json()["draft"]
    r=owner.post("/api/v1/inventory/documents",draft)
    assert r.status_code==201,r.text
    d=r.json()["id"]
    path=f"/api/v1/inventory/documents/{d}"
    for qty in (8*KG,9*KG):
        r=owner.post(path+"/lines/1/check",{"status":"short","received_qty_micro":qty})
        assert r.status_code==200,r.text
    with inv["app"].state.session_factory() as s:
        line=s.scalar(select(SupplierDocumentLine).where(SupplierDocumentLine.document_id==d))
        assert (line.qty_micro,line.net_cents,line.supplier_name)==(10*KG,5000,"Kartul")
        assert s.get(Item,line.item_id).uom=="kg"
        checks=list(s.scalars(select(ReceivingCheck).where(ReceivingCheck.document_id==d).order_by(ReceivingCheck.id)))
        assert [(c.received_qty_micro,c.received_net_cents) for c in checks]==[(8*KG,4000),(9*KG,4500)]
        audit=[json.loads(x.detail) for x in s.scalars(select(AuthEvent).where(AuthEvent.event=="stock.line_checked").order_by(AuthEvent.id))]
        assert [(x["document"],x["now"]["received_qty_micro"],(x["was"] or {}).get("received_qty_micro")) for x in audit]==[(d,8*KG,None),(d,9*KG,8*KG)]
        assert list(s.scalars(select(StockMovement).where(StockMovement.ref_id==d)))==[]
    assert owner.post(path+"/post").status_code==200
    assert owner.post(path+"/post").status_code==409
    recipe(inv,per_portion=200_000)
    a.open_drawer();sale=a.sell([("SUPP",5)],5*GROSS_10_NET)
    assert sale.status_code==201,sale.text
    run_worker(inv);run_worker(inv)
    with inv["app"].state.session_factory() as s:
        doc=s.get(SupplierDocument,d)
        assert doc.status=="posted" and doc.posted_by and doc.posted_at
        moves=list(s.scalars(select(StockMovement).where(StockMovement.item_id==inv["potato"]).order_by(StockMovement.id)))
        assert [(m.kind,m.qty_micro,m.value_cents,m.cogs_cents) for m in moves]==[
            ("receipt",9*KG,4500,0),("sale_consumption",-KG,-500,500)]
        assert moves[0].ref_id==d and moves[0].warehouse_id==inv["wh"] and moves[0].ref_line==1
        assert moves[1].ref_id==sale.json()["id"] and moves[1].warehouse_id==inv["wh"]
        exports=list(s.scalars(select(ExportQueue).where(ExportQueue.tenant_id=="t-a")))
        assert exports and all(x.status=="pending" and x.receipt_id is None for x in exports)
    assert stock(inv,inv["potato"])==(8*KG,4000)
    assert (recon(inv)["stock_value_cents"],recon(inv)["cogs_cents"])==(4000,500)
    ai=read(owner,"stock",{"warehouse_id":inv["wh"],"item_query":"Kartul"})
    assert [(r["qty_micro"],r["value_cents"]) for r in ai["rows"]]==[(8*KG,4000)]
    margin=inv["m"].get("/api/v1/inventory/margin?business_date=2026-03-10").json()
    assert (margin["net_revenue_cents"],margin["cogs_cents"],margin["gross_margin_cents"])==(5000,500,4500)


def test_receiving_long_note_kept_and_audit_is_machine_readable(inv,people):
    import json
    from sqlalchemy import select
    from axar_pos.models import AuthEvent, ReceivingCheck
    owner=people[0];e=extraction(inv);p=preview(owner,e)
    draft=preparation(owner,e,p,inv["potato"]).json()["draft"]
    d=owner.post("/api/v1/inventory/documents",draft).json()["id"]
    note='Õ"ä\\'*50
    assert len(note)==200
    path=f"/api/v1/inventory/documents/{d}/lines/1/check"
    for qty in (8*KG,9*KG):
        r=owner.post(path,{"status":"short","received_qty_micro":qty,"note":note})
        assert r.status_code==200,r.text
    with inv["app"].state.session_factory() as s:
        checks=list(s.scalars(select(ReceivingCheck).where(ReceivingCheck.document_id==d).order_by(ReceivingCheck.id)))
        assert [x.note for x in checks]==[note,note]
        events=list(s.scalars(select(AuthEvent).where(AuthEvent.event=="stock.line_checked").order_by(AuthEvent.id)))
        details=[json.loads(x.detail) for x in events]
        assert [x["check_id"] for x in details]==[x.id for x in checks]
        assert details[-1]["now"]["received_qty_micro"]==9*KG
        assert details[-1]["was"]["received_qty_micro"]==8*KG
