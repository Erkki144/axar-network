"""Private source bytes and original quantities follow an ordinary receiving draft."""
import base64
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select
from axar_pos.models import AuthEvent, ReceivingSource, SupplierDocument, SupplierDocumentLine, StockMovement, AppendOnlyViolation
from test_ai_receiving import extraction, preview
from test_inventory import inv, KG
from test_people_admin import people
from test_receiving_checks import stock

# A synthetic 1x1 PNG; the archive stores bytes, never renders them.
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRkUAAAAASUVORK5CYII=")
ARCHIVE = "/api/v1/admin/ai/receiving/archive"


def request_body(inv,owner,raw=PNG,doc_no=None):
    e=extraction(inv);e["source_sha256"]=hashlib.sha256(raw).hexdigest()
    if doc_no:e["doc_no"]=doc_no
    p=preview(owner,e)
    review={"extraction":e,"preview_hash":p["preview_hash"],"document_confirmed":True,
            "choices":[{"line_no":1,"item_id":inv["potato"],"confirmed":True,"vat_recoverable":True}]}
    r=owner.post("/api/v1/admin/ai/receiving/prepare",review)
    assert r.status_code==200,r.text
    return {"review":review,"selection_hash":r.json()["selection_hash"],"media_type":"image/png",
            "content_b64":base64.b64encode(raw).decode()}


def test_original_and_units_atomic_and_readable_after_post(inv,people):
    owner=people[0];body=request_body(inv,owner)
    r=owner.post(ARCHIVE,body);assert r.status_code==201,r.text
    got=r.json();d=got["document_id"]
    assert got["original_archived"] and got["status"]=="draft"
    assert got["evidence"]["review"]["extraction"]["lines"][0]["quantity"]=="10000"
    assert got["evidence"]["review"]["extraction"]["lines"][0]["unit"]=="g"
    assert got["evidence"]["selection"][0]["qty_micro"]==10*KG
    assert got["evidence"]["selection"][0]["uom"]=="kg"
    assert stock(inv,inv["potato"])==(0,0)
    again=owner.post(ARCHIVE,body);assert again.status_code==200,again.text
    assert again.json()["document_id"]==d
    with inv["app"].state.session_factory() as s:
        src=s.get(ReceivingSource,d)
        assert src.content==PNG and src.size_bytes==len(PNG)
        assert src.source_sha256==hashlib.sha256(PNG).hexdigest()
        assert len(list(s.scalars(select(SupplierDocument))))==1
        ln=s.scalar(select(SupplierDocumentLine).where(SupplierDocumentLine.document_id==d))
        assert (ln.qty_micro,ln.net_cents)==(10*KG,5000)
        event=s.scalar(select(AuthEvent).where(AuthEvent.event=="stock.source_archived"))
        assert json.loads(event.detail)["document"]==d and base64.b64encode(PNG).decode() not in event.detail
        src.evidence_json="{}"
        with pytest.raises(AppendOnlyViolation):s.flush()
        s.rollback()
    path=f"/api/v1/inventory/documents/{d}"
    assert owner.post(path+"/post").status_code==422
    assert owner.post(path+"/lines/1/check",{"status":"ok"}).status_code==200
    assert owner.post(path+"/post").status_code==200
    assert stock(inv,inv["potato"])==(10*KG,5000)
    path=f"/api/v1/admin/ai/receiving/sources/{d}"
    assert owner.get(path).json()["status"]=="posted"
    r=owner.get(path+"/original")
    assert r.status_code==200 and r.content==PNG and r.headers["content-disposition"].startswith("attachment")
    assert r.headers["cache-control"]=="no-store" and r.headers["x-content-type-options"]=="nosniff"
    assert inv["m"].get(path).status_code==403


@pytest.mark.parametrize("kind",["wrong_digest","wrong_format","wrong_encoding","missing_confirmation","stale_selection"])
def test_failed_archive_creates_no_document_or_stock(inv,people,kind):
    owner=people[0];body=request_body(inv,owner)
    if kind=="wrong_digest":body["content_b64"]=base64.b64encode(PNG+b"x").decode()
    if kind=="wrong_format":body["media_type"]="application/pdf"
    if kind=="wrong_encoding":body["content_b64"]="???"
    if kind=="missing_confirmation":body["review"]["document_confirmed"]=False
    if kind=="stale_selection":body["selection_hash"]="a"*64
    r=owner.post(ARCHIVE,body);assert r.status_code in (409,422),r.text
    with inv["app"].state.session_factory() as s:
        assert not list(s.scalars(select(ReceivingSource)))
        assert not list(s.scalars(select(SupplierDocument)))
        assert not list(s.scalars(select(StockMovement)))


def test_same_original_cannot_be_used_for_a_second_document(inv,people):
    owner=people[0];body=request_body(inv,owner)
    assert owner.post(ARCHIVE,body).status_code==201
    other=request_body(inv,owner,doc_no="OTHER")
    assert owner.post(ARCHIVE,other).status_code==409
    with inv["app"].state.session_factory() as s:
        assert len(list(s.scalars(select(SupplierDocument))))==1
        assert len(list(s.scalars(select(ReceivingSource))))==1


def test_concurrent_exact_retry_one_source_and_draft(inv,people):
    owner=people[0];body=request_body(inv,owner)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:owner.post(ARCHIVE,body),range(2)))
    assert sorted(x.status_code for x in results)==[200,201],[x.text for x in results]
    assert len({x.json()["document_id"] for x in results})==1
    assert stock(inv,inv["potato"])==(0,0)


def test_other_company_owner_cannot_read_or_replay(inv,people,b):
    owner=people[0];body=request_body(inv,owner)
    d=owner.post(ARCHIVE,body).json()["document_id"]
    other=b.as_role("owner")
    path=f"/api/v1/admin/ai/receiving/sources/{d}"
    assert other.get(path).status_code==404
    assert other.get(path+"/original").status_code==404
    assert other.post(ARCHIVE,body).status_code==404


def test_failure_after_source_flush_rolls_back_both_rows(inv,people,monkeypatch):
    from axar_pos import receiving_source,services
    owner=people[0];body=request_body(inv,owner)
    real=receiving_source.auth.audit
    def fail(*args,**kwargs):
        if len(args)>2 and args[2]=="stock.source_archived":
            raise services.Conflict("synthetic transaction interruption")
        return real(*args,**kwargs)
    monkeypatch.setattr(receiving_source.auth,"audit",fail)
    r=owner.post(ARCHIVE,body)
    assert r.status_code==409,r.text
    with inv["app"].state.session_factory() as s:
        assert not list(s.scalars(select(ReceivingSource)))
        assert not list(s.scalars(select(SupplierDocument)))
        assert not list(s.scalars(select(StockMovement)))
    monkeypatch.setattr(receiving_source.auth,"audit",real)
    assert owner.post(ARCHIVE,body).status_code==201


def test_oversized_request_rejected_without_parsing_or_form_cache(inv,people,monkeypatch):
    from axar_pos import receiving_source
    owner=people[0];body=request_body(inv,owner)
    monkeypatch.setattr(receiving_source,"MAX_REQUEST",100)
    r=owner.post(ARCHIVE,body,headers={"X-Form-Key":"synthetic-oversized-upload"})
    assert r.status_code==413,r.text
    with inv["app"].state.session_factory() as s:
        assert not list(s.scalars(select(ReceivingSource)))


def test_postgres_source_rls_grants_and_no_schema_drift(inv,people,database_urls):
    if not database_urls[1]:pytest.skip("real PostgreSQL only")
    from sqlalchemy import text
    from sqlalchemy.exc import ProgrammingError
    from test_postgres import app_conn
    from test_migration_late_cost_shares import _migrate
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from axar_pos.models import Base
    owner=people[0];d=owner.post(ARCHIVE,request_body(inv,owner)).json()["document_id"]
    app=inv["app"]
    with app_conn(app,"t-b") as c:
        assert c.scalar(text("SELECT count(*) FROM receiving_sources"))==0
    with app_conn(app,"t-a") as c:
        assert c.scalar(text("SELECT count(*) FROM receiving_sources"))==1
    for sql in ("UPDATE receiving_sources SET size_bytes=1","DELETE FROM receiving_sources"):
        with app_conn(app,"t-a") as c:
            with pytest.raises(ProgrammingError,match="permission denied"):c.execute(text(sql))
    with app.state.admin_engine.connect() as c:
        assert compare_metadata(MigrationContext.configure(c),Base.metadata)==[]
    with pytest.raises(RuntimeError,match="Original source evidence exists"):_migrate(database_urls[1],"0070",down=True)
    assert owner.get(f"/api/v1/admin/ai/receiving/sources/{d}/original").content==PNG


def test_archive_search_includes_cancelled_original_and_is_tenant_scoped(inv,people,b):
    owner=people[0];body=request_body(inv,owner)
    d=owner.post(ARCHIVE,body).json()["document_id"]
    path="/api/v1/admin/ai/receiving/sources?doc_no=OCR-SYNTHETIC"
    assert owner.get(path).json()["rows"][0]["document_id"]==d
    assert b.as_role("owner").get(path).json()["rows"]==[]
    assert inv["m"].get(path).status_code==403
    assert owner.post(f"/api/v1/inventory/documents/{d}/cancel").status_code==200
    rows=owner.get(path).json()["rows"]
    assert len(rows)==1 and rows[0]["status"]=="cancelled" and rows[0]["doc_no"]=="OCR-SYNTHETIC"
    assert owner.get(f"/api/v1/admin/ai/receiving/sources/{d}/original").content==PNG


def test_corrected_draft_keeps_original_proof_and_independent_current_values(inv,people,b):
    owner=people[0];body=request_body(inv,owner)
    r=owner.post(ARCHIVE,body);assert r.status_code==201,r.text
    original=r.json();d1=original["document_id"]
    draft=original["evidence"]["draft"]
    draft["replaces_document_id"]=d1;draft["doc_no"]="CORRECTED-NOTE";draft["paper_net_cents"]=4500
    draft["lines"][0]["qty_micro"]=9*KG;draft["lines"][0]["net_cents"]=4500
    r=owner.post("/api/v1/inventory/documents",draft);assert r.status_code==201,r.text
    d2=r.json()["id"];assert d2!=d1
    assert stock(inv,inv["potato"])==(0,0)
    found=owner.get("/api/v1/admin/ai/receiving/sources?doc_no=CORRECTED-NOTE").json()["rows"]
    assert len(found)==1 and found[0]["document_id"]==d2 and found[0]["source_document_id"]==d1
    assert found[0]["source_scope"]=="earlier_version"
    path=f"/api/v1/admin/ai/receiving/sources/{d2}"
    current=owner.get(path).json()
    assert current["status"]=="draft" and current["source_status"]=="cancelled"
    assert current["source_scope"]=="earlier_version"
    assert [v["document_id"] for v in current["versions"]]==[d2,d1]
    assert current["evidence"]["draft"]["lines"][0]["qty_micro"]==10*KG
    assert owner.get(path+"/original").content==PNG
    assert b.as_role("owner").get(path).status_code==404
    assert b.as_role("owner").get(path+"/original").status_code==404
    assert b.as_role("owner").get("/api/v1/admin/ai/receiving/sources?doc_no=CORRECTED-NOTE").json()["rows"]==[]
    with inv["app"].state.session_factory() as s:
        assert len(list(s.scalars(select(ReceivingSource))))==1
        doc=s.get(SupplierDocument,d1);assert doc.replaced_by_id==d2 and doc.status=="cancelled"
        old=s.scalar(select(SupplierDocumentLine).where(SupplierDocumentLine.document_id==d1))
        new=s.scalar(select(SupplierDocumentLine).where(SupplierDocumentLine.document_id==d2))
        assert (old.qty_micro,old.net_cents,new.qty_micro,new.net_cents)==(10*KG,5000,9*KG,4500)
    p=f"/api/v1/inventory/documents/{d2}"
    assert owner.post(p+"/post").status_code==422
    assert owner.post(p+"/lines/1/check",{"status":"ok"}).status_code==200
    assert owner.post(p+"/post").status_code==200
    assert stock(inv,inv["potato"])==(9*KG,4500)
    assert owner.get(path).json()["status"]=="posted"
    assert owner.get(path+"/original").content==PNG


def test_reverse_lineage_ambiguity_fails_closed(inv,people):
    owner=people[0];d=owner.post(ARCHIVE,request_body(inv,owner)).json()
    old=d["document_id"];draft=d["evidence"]["draft"]
    draft["replaces_document_id"]=old;draft["doc_no"]="D2"
    corrected=owner.post("/api/v1/inventory/documents",draft).json()["id"]
    # Synthetic corrupt legacy data: a second predecessor. Never "choose the first".
    normal=d["evidence"]["draft"]
    normal["doc_no"]="EXTRA"
    normal.pop("replaces_document_id",None)
    extra=owner.post("/api/v1/inventory/documents",normal).json()["id"]
    with inv["app"].state.session_factory.begin() as s:s.get(SupplierDocument,extra).replaced_by_id=corrected
    path=f"/api/v1/admin/ai/receiving/sources/{corrected}"
    assert owner.get(path).status_code==409
    assert owner.get(path+"/original").status_code==409
