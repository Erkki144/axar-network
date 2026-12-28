"""A populated source archive survives actual PostgreSQL backup/restore."""
import hashlib
import os
import pytest
from sqlalchemy import create_engine,text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ProgrammingError
from fastapi.testclient import TestClient
from axar_pos import backup
from axar_pos.api import create_app
from axar_pos.config import Settings
from test_inventory import inv,KG
from test_people_admin import people
from test_receiving_source import request_body,ARCHIVE,PNG
from test_backup_restore import empty_db

pytestmark=pytest.mark.skipif(not os.environ.get("AXAR_TEST_PG"),reason="PostgreSQL only")


def test_corrected_source_bytes_and_grants_survive_real_restore(inv,people,settings,tmp_path,empty_db):
    owner=people[0]
    r=owner.post(ARCHIVE,request_body(inv,owner));assert r.status_code==201,r.text
    original=r.json();d1=original["document_id"]
    draft=original["evidence"]["draft"];draft["replaces_document_id"]=d1;draft["doc_no"]="RESTORE-CORRECTION"
    draft["paper_net_cents"]=4500;draft["lines"][0]["qty_micro"]=9*KG;draft["lines"][0]["net_cents"]=4500
    r=owner.post("/api/v1/inventory/documents",draft);assert r.status_code==201,r.text
    d2=r.json()["id"]
    path=f"/api/v1/inventory/documents/{d2}"
    assert owner.post(path+"/lines/1/check",{"status":"ok"}).status_code==200
    assert owner.post(path+"/post").status_code==200
    dump=tmp_path/"source.dump"
    manifest=backup.dump(settings.admin_database_url,dump)
    assert manifest["tables"]["receiving_sources"]["rows"]==1
    backup.restore(empty_db,dump)
    assert backup.verify(empty_db,dump)==[]
    app_url=make_url(settings.database_url).set(database=make_url(empty_db).database).render_as_string(hide_password=False)
    engine=create_engine(app_url)
    try:
        with engine.connect() as c:
            assert c.scalar(text("SELECT count(*) FROM receiving_sources"))==0
            c.execute(text("SELECT set_config('app.tenant_id','t-a',true)"))
            row=c.execute(text("SELECT content, source_sha256 FROM receiving_sources")).one()
            assert bytes(row.content)==PNG and row.source_sha256==hashlib.sha256(PNG).hexdigest()
        with engine.connect() as c:
            c.execute(text("SELECT set_config('app.tenant_id','t-a',true)"))
            with pytest.raises(ProgrammingError,match="permission denied"):c.execute(text("DELETE FROM receiving_sources"))
    finally:engine.dispose()
    restored=create_app(Settings(database_url=app_url,admin_database_url=empty_db,demo_identity=True,clock=settings.clock))
    try:
        with TestClient(restored) as c:
            h={"X-Tenant-ID":"t-a","X-Cashier-ID":"restored-owner","X-Role":"owner"}
            p=f"/api/v1/admin/ai/receiving/sources/{d2}"
            meta=c.get(p,headers=h).json()
            assert meta["source_document_id"]==d1 and meta["status"]=="posted" and meta["source_scope"]=="earlier_version"
            assert c.get(p+"/original",headers=h).content==PNG
            assert c.get(p,headers={**h,"X-Tenant-ID":"t-b"}).status_code==404
            stock=c.get("/api/v1/inventory/stock",headers=h).json()
            assert [(r["qty_micro"],r["value_cents"]) for r in stock if r["item_id"]==inv["potato"]]==[(9*KG,4500)]
    finally:
        restored.state.engine.dispose();restored.state.admin_engine.dispose()
