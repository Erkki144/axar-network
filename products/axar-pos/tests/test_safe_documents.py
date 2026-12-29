"""SAFE source provenance and draft generation: synthetic evidence only."""
import base64
import hashlib
from uuid import uuid4
from sqlalchemy import text
from test_auth import world,settings,shop  # noqa:F401
from test_office_places import manager_office

BASE="/api/v1/admin/safe/documents"
SOURCE="Külmiku temperatuur hommikul\nPuhastus ja desinfitseerimine\nSaatelehe partii ja kõlblik kuni\n"
def key():return str(uuid4())
def body(loc,raw=None,media="text/plain"):
    raw=SOURCE.encode() if raw is None else raw
    return {"request_key":key(),"location_id":loc,"title":"Testplaan",
            "authority_reference":"Sünteetiline viide","filename":"plaan.txt","media_type":media,
            "content_b64":base64.b64encode(raw).decode()}

def test_private_original_and_only_draft_fields(world,shop):
    owner=shop["adm"];p=body(shop["loc"])
    r=owner.post(BASE,p);assert r.status_code==201,r.text
    data=r.json();d=data["document"];draft=data["draft"];did=d["id"]
    assert d["authority_status"]=="recorded_not_verified"
    assert d["sha256"]==hashlib.sha256(SOURCE.encode()).hexdigest()
    assert draft["revision"]==1 and draft["state"]=="draft"
    assert [f["kind"] for f in draft["fields"]]==["temperature","check","text"]
    assert [f["source_line"] for f in draft["fields"]]==[1,2,3]
    assert all(f["frequency"]==f["limit_text"]=="" for f in draft["fields"])
    assert owner.post(BASE,p).json()==data
    assert owner.post(BASE,{**p,"title":"Different"}).status_code==409
    assert owner.post(BASE,{**p,"request_key":key()}).status_code==409
    orig=owner.get(BASE+"/"+did+"/original")
    assert orig.status_code==200 and orig.content==SOURCE.encode()
    assert orig.headers["cache-control"]=="no-store" and orig.headers["content-disposition"].startswith("attachment")
    assert owner.get(BASE+"/"+did).json()==data
    assert owner.get(BASE).json()==[d]
    with world.app.state.admin_engine.connect() as c:
        row=c.execute(text("select original_enc,metadata_enc from safe_documents")).one()
        assert SOURCE not in row.original_enc and "Testplaan" not in row.metadata_enc
        assert c.scalar(text("select count(*) from safe_form_revisions"))==1
    other=world.admin("t-b")
    assert other.get(BASE+"/"+did).status_code==404
    assert other.get(BASE).json()==[]
    assert other.post(BASE,body(shop["loc"])).status_code==404
    manager=manager_office(shop,world,shop["manager"],login="safe-manager")
    assert manager.get(BASE).status_code==403
    assert manager.get(BASE+"/"+did+"/original").status_code==403
    assert shop["till"].get(BASE).status_code==403

def test_manual_transcription_and_edit_versions(world,shop):
    owner=shop["adm"]
    p=body(shop["loc"],b"\x89PNG\r\n\x1a\nsynthetic-image","image/png")
    r=owner.post(BASE,p);assert r.status_code==201,r.text
    d=r.json()["document"];did=d["id"];draft=r.json()["draft"]
    assert not draft["fields"] and draft["extraction_origin"]=="transcription_needed"
    endpoint=BASE+"/"+did+"/draft"
    draft_body={"request_key":key(),"expected_revision":1,"transcription":SOURCE,"fields":[]}
    v=owner.post(endpoint,draft_body);assert v.status_code==201,v.text
    result=v.json();assert result["revision"]==2 and len(result["fields"])==3
    assert owner.post(endpoint,draft_body).json()==result
    field={**result["fields"][0],"label":"Külmik 1","frequency":"Iga hommik","limit_text":"Kinnitatud plaani piir"}
    edit={"request_key":key(),"expected_revision":2,"fields":[field]}
    updated=owner.post(endpoint,edit);assert updated.status_code==201,updated.text
    assert updated.json()["fields"]==[field] and updated.json()["state"]=="draft"
    stale=owner.post(endpoint,{**edit,"request_key":key()});assert stale.status_code==409
    invalid=owner.post(endpoint,{"request_key":key(),"expected_revision":3,"fields":[{**field,"source_line":999}]})
    assert invalid.status_code==422
    assert owner.get(BASE+"/"+did).json()["draft"]["revision"]==3
    history=owner.get(BASE+"/"+did+"/history").json()
    assert [v["revision"] for v in history]==[1,2,3] and history[1]["fields"]==result["fields"]
    assert owner.get(BASE+"/"+did+"/original").content==b"\x89PNG\r\n\x1a\nsynthetic-image"
    with world.app.state.admin_engine.connect() as c:
        assert c.scalar(text("select count(*) from safe_form_revisions"))==3

def test_wrong_media_and_empty_document_are_refused(world,shop):
    owner=shop["adm"]
    for raw,media in [(b"", "text/plain"),(b"not a PDF","application/pdf"),(b"\xff", "text/plain")]:
        assert owner.post(BASE,body(shop["loc"],raw,media)).status_code==422
    assert owner.get(BASE).json()==[]


def synthetic_pdf():
    stream=b"BT /F1 14 Tf 50 700 Td (Temperatuur hommikul) Tj ET"
    objects=[b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length "+str(len(stream)).encode()+b" >>\nstream\n"+stream+b"\nendstream"]
    data=b"%PDF-1.4\n";offsets=[0]
    for i,obj in enumerate(objects,1):
        offsets.append(len(data));data+=str(i).encode()+b" 0 obj\n"+obj+b"\nendobj\n"
    xref=len(data);data+=b"xref\n0 6\n0000000000 65535 f \n"
    for off in offsets[1:]:data+=f"{off:010d} 00000 n \n".encode()
    return data+b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n"+str(xref).encode()+b"\n%%EOF\n"


def test_pdf_extraction_available_or_explicitly_needs_transcription(world,shop):
    import shutil
    original=synthetic_pdf()
    p=body(shop["loc"],original,"application/pdf")
    p["filename"]="sunteetiline.pdf"
    resp=shop["adm"].post(BASE,p);assert resp.status_code==201,resp.text
    r=resp.json()
    if shutil.which("pdftotext") and shutil.which("prlimit"):
        assert r["draft"]["extraction_origin"]=="local_pdf_text_unverified"
        assert r["draft"]["fields"][0]["kind"]=="temperature"
    else:
        assert r["draft"]["extraction_origin"]=="transcription_needed"
        assert not r["draft"]["fields"]
    assert shop["adm"].get(BASE+"/"+r["document"]["id"]+"/original").content==original


def test_signed_container_is_only_opaque_archived_evidence(world,shop):
    # Synthetic ZIP header, not a purported valid signed container.
    raw=b"PK\x03\x04synthetic-container"
    p=body(shop["loc"],raw,"application/vnd.etsi.asic-e+zip");p["filename"]="sunteetiline.asice"
    resp=shop["adm"].post(BASE,p);assert resp.status_code==201,resp.text
    r=resp.json()
    assert r["document"]["authority_status"]=="recorded_not_verified"
    assert r["draft"]["extraction_origin"]=="transcription_needed"
    assert r["draft"]["fields"]==[]
    assert shop["adm"].get(BASE+"/"+r["document"]["id"]+"/original").content==raw


def test_safe_original_and_versions_are_append_only_on_pg(world,shop,database_urls):
    if not database_urls[1]:
        import pytest
        pytest.skip("actual PostgreSQL grants/RLS require PostgreSQL")
    import pytest
    from test_postgres import app_conn
    from sqlalchemy.exc import ProgrammingError
    from test_offline_authority import _migrate
    r=shop["adm"].post(BASE,body(shop["loc"]));assert r.status_code==201,r.text
    for table in ("safe_documents","safe_form_revisions"):
        with app_conn(world.app,"t-a") as c:
            assert c.scalar(text(f"SELECT count(*) FROM {table}"))==1
        with app_conn(world.app,"t-b") as c:
            assert c.scalar(text(f"SELECT count(*) FROM {table}"))==0
        with app_conn(world.app,"t-a") as c,pytest.raises(ProgrammingError,match="permission denied"):
            c.execute(text(f"DELETE FROM {table}"))
    with pytest.raises(RuntimeError,match="SAFE source evidence"):
        _migrate(database_urls[1],"0095",down=True)
