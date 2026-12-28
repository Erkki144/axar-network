"""Private page windows preserve provenance, not inferred readings."""
import hashlib
import shutil
import pytest
from sqlalchemy import text
from axar_pos import safe_source_pages as pages, safe_documents as sd
from test_safe_documents import synthetic_pdf, BASE, body, world, settings, shop  # noqa:F401
from test_office_places import manager_office


def test_source_pages_retain_exact_per_page_evidence(monkeypatch):
    raw=synthetic_pdf()
    def reader(tool,args,source,deadline):
        assert source==raw
        if tool=="pdfinfo":return "Pages: 12\n",None
        n=int(args[1]);return f"\nTemperatuur {n}\n\nPuhastus {n}\n\f",None
    monkeypatch.setattr(pages,"_read",reader)
    a=pages.inspect_pdf(raw,1,8);b=pages.inspect_pdf(raw,9,8)
    assert a["source_sha256"]==hashlib.sha256(raw).hexdigest()
    assert a["page_count"]==12 and a["next_page"]==9
    assert b["next_page"] is None and [p["page"] for p in a["pages"]+b["pages"]]==list(range(1,13))
    for p in a["pages"]+b["pages"]:
        assert p["text_sha256"]==hashlib.sha256(p["text"].encode()).hexdigest()
        assert [x["source_line"] for x in p["candidates"]]==[2,4]
        for c in p["candidates"]:
            assert c["label"]==p["text"].splitlines()[c["source_line"]-1]
            assert c["frequency"]==c["limit_text"]==""
    assert a["review_required"] is True and a["status"]=="window_unverified"
    assert pages.inspect_pdf(raw,9,8)==b
    for start,count in [(0,1),(1,9),(13,1),(True,1)]:
        with pytest.raises(sd.InvalidSource):pages.inspect_pdf(raw,start,count)


def test_source_pages_explicitly_report_missing_and_oversized(monkeypatch):
    raw=synthetic_pdf()
    def reader(tool,args,source,deadline):
        if tool=="pdfinfo":return "Pages: 5\n",None
        return {1:("\f",None),2:(None,"extraction_failed"),3:("x"*(pages.MAX_PAGE_TEXT+1),None),
                4:(None,"budget_exhausted"),5:("Temperatuur\n\f",None)}[int(args[1])]
    monkeypatch.setattr(pages,"_read",reader)
    result=pages.inspect_pdf(raw,1,5)
    assert result["status"]=="window_needs_manual_review"
    assert [p["status"] for p in result["pages"]]==["manual_transcription_needed","extraction_failed","page_too_large","budget_exhausted","text_unverified"]
    assert all(not p["text"] and not p["candidates"] and p["text_sha256"] is None for p in result["pages"][:4])
    assert result["pages"][4]["candidates"][0]["limit_text"]==""


def test_source_pages_local_reader_or_explicit_unavailable():
    result=pages.inspect_pdf(synthetic_pdf(),1,1)
    if not all(shutil.which(x) for x in ("pdfinfo","pdftotext","prlimit")):
        assert result["status"] in {"reader_unavailable","window_needs_manual_review"}
    else:
        if result["status"]=="window_unverified":
            assert result["page_count"]==1 and result["pages"][0]["candidates"][0]["label"]=="Temperatuur hommikul"
        else:assert result["status"] in {"extraction_failed","metadata_unavailable","window_needs_manual_review"}
    assert result["review_required"] is True


def test_source_page_window_preserves_original_and_draft(world,shop,monkeypatch):
    raw=synthetic_pdf();owner=shop["adm"]
    p=body(shop["loc"],raw,"application/pdf");p["filename"]="sunteetiline.pdf"
    upload=owner.post(BASE,p);assert upload.status_code==201,upload.text
    doc=upload.json();url=BASE+"/"+doc["document"]["id"]
    def reader(tool,args,source,deadline):
        assert source==raw
        if tool=="pdfinfo":return "Pages: 12\n",None
        return "Temperatuur hommikul\n\f",None
    monkeypatch.setattr(pages,"_read",reader)
    a=owner.get(url+"/pages?start=1&count=8");assert a.status_code==200,a.text
    assert a.headers["cache-control"]=="no-store" and a.json()["next_page"]==9
    assert a.json()["source_sha256"]==doc["document"]["sha256"]
    b=owner.get(url+"/pages?start=9&count=8");assert b.status_code==200,b.text
    assert b.json()["next_page"] is None and len(b.json()["pages"])==4
    assert owner.get(url).json()==doc and owner.get(url+"/original").content==raw
    with world.app.state.admin_engine.connect() as c:
        assert c.scalar(text("select count(*) from safe_form_revisions"))==1
        assert c.scalar(text("select count(*) from safe_publications"))==0
        assert c.scalar(text("select count(*) from safe_observations"))==0
    assert owner.get(url+"/pages?start=13").status_code==422
    assert owner.get(url+"/pages?count=9").status_code==422
    assert world.admin("t-b").get(url+"/pages").status_code==404
    manager=manager_office(shop,world,shop["manager"],login="safe-page-manager")
    assert manager.get(url+"/pages").status_code==403
    assert shop["till"].get(url+"/pages").status_code==403
