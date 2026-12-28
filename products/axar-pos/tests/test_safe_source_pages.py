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


def test_selected_pages_are_versioned_and_never_implicitly_reviewed(world,shop,monkeypatch):
    from test_safe_documents import key
    from test_safe_registers import publish_payload,A
    raw=synthetic_pdf();owner=shop["adm"]
    p=body(shop["loc"],raw,"application/pdf");p["filename"]="sunteetiline.pdf"
    original=owner.post(BASE,p).json();d=original["document"];url=BASE+"/"+d["id"]
    first=original["draft"]
    def reader(tool,args,source,deadline):
        assert source==raw
        if tool=="pdfinfo":return "Pages: 12\n",None
        return f"\nTemperatuur {args[1]}\n\f",None
    monkeypatch.setattr(pages,"_read",reader)
    def anchor(start):
        p=owner.get(url+f"/pages?start={start}&count=1").json()["pages"][0]
        return {"page":start,"line":2,"page_text_sha256":p["text_sha256"]}
    def selection(existing,start,replace=False):
        return {"request_key":key(),"expected_revision":existing["revision"],"expected_hash":existing["hash"],"source_sha256":d["sha256"],"start_page":start,"count":1,"replace_existing":replace,"selected":[anchor(start)]}
    a=selection(first,1,True)
    assert owner.post(url+"/page-selection",{**a,"replace_existing":False}).status_code==422
    assert owner.post(url+"/page-selection",{**a,"selected":[{**a["selected"][0],"page_text_sha256":"0"*64}]}).status_code==409
    saved=owner.post(url+"/page-selection",a);assert saved.status_code==201,saved.text
    v2=saved.json();assert v2["revision"]==2 and v2["generation_status"]=="page_selection_unreviewed"
    assert v2["source_text"]=="Temperatuur 1" and v2["page_scope"]["anchors"][0]["line"]==2
    assert v2["fields"][0]["frequency"]==v2["fields"][0]["limit_text"]==""
    assert owner.post(url+"/page-selection",a).json()==v2
    assert owner.post(url+"/page-selection",{**a,"request_key":key()}).status_code==409
    assert owner.get(url+"/history").json()[0]==first
    # A worker or owner cannot implicitly activate a draft merely by choosing lines.
    day=owner.get(A+"/daily").json()["business_day"]
    assert owner.post(A+"/publications",publish_payload(d,v2,day,shop["cashier"])).status_code==422
    f={**v2["fields"][0],"label":"Kontrollitud külmik 1","frequency":"iga päev","limit_text":"Sünteetiline nõue"}
    update={"request_key":key(),"expected_revision":v2["revision"],"fields":[f]}
    v3=owner.post(url+"/draft",update).json();assert v3["generation_status"]=="page_selection_unreviewed"
    assert v3["page_scope"]["anchors"]==v2["page_scope"]["anchors"]
    assert owner.post(url+"/draft",{**update,"request_key":key(),"expected_revision":v3["revision"],"transcription":"changed"}).status_code==422
    b=selection(v3,9)
    v4r=owner.post(url+"/page-selection",b);assert v4r.status_code==201,v4r.text
    v4=v4r.json();assert v4["source_text"]=="Temperatuur 1\nTemperatuur 9"
    assert v4["fields"][0]==f and v4["fields"][1]["source_line"]==2
    assert [a["page"] for a in v4["page_scope"]["anchors"]]==[1,9]
    assert v4["page_scope"]["review_status"]=="partial_source_unverified"
    assert owner.post(url+"/page-selection",selection(v4,9)).status_code==422
    assert owner.post(url+"/draft",{"request_key":key(),"expected_revision":v4["revision"],"fields":v4["fields"],"page_reviewed":True}).status_code==422
    v5r=owner.post(url+"/draft",{"request_key":key(),"expected_revision":v4["revision"],"fields":v4["fields"],"page_reviewed":True,"page_review_note":"Sünteetiline allika ulatuse kontroll; valitud kaks vajalikku kohta."})
    assert v5r.status_code==201,v5r.text
    v5=v5r.json();assert v5["generation_status"]=="user_reviewed_draft"
    assert v5["page_scope"]["review_status"]=="owner_reviewed_scope_not_authority_verified"
    assert v5["page_scope"]["anchors"]==v4["page_scope"]["anchors"]
    assert owner.get(url+"/original").content==raw
    assert owner.get(url+"/history").json()[1]==v2
    with world.app.state.admin_engine.connect() as c:
        assert c.scalar(text("select count(*) from safe_publications"))==0
        assert c.scalar(text("select count(*) from safe_observations"))==0
    assert world.admin("t-b").post(url+"/page-selection",b).status_code==404
    manager=manager_office(shop,world,shop["manager"],login="safe-select-manager")
    assert manager.post(url+"/page-selection",b).status_code==403
    # All fields require explicit reviewed requirements before publication.
    rules=[{"field_index":i,"assigned_staff_id":shop["cashier"],"due_minute":60+60*i,"min_tenths":20,"max_tenths":60} for i in range(2)]
    actual={**publish_payload(d,v5,day,shop["cashier"]),"rules":rules}
    assert owner.post(A+"/publications",actual).status_code==422
    reviewed_fields=[{**f,"frequency":"iga päev","limit_text":"Sünteetiline nõue"} for f in v5["fields"]]
    v6r=owner.post(url+"/draft",{"request_key":key(),"expected_revision":v5["revision"],"fields":reviewed_fields,"page_reviewed":True,"page_review_note":"Sünteetiline täpsustatud allika ulatuse kontroll"})
    assert v6r.status_code==201,v6r.text
    v6=v6r.json()
    plan=owner.post(A+"/publications",{**publish_payload(d,v6,day,shop["cashier"]),"rules":rules});assert plan.status_code==201,plan.text
    plan=plan.json();assert plan["source_revision"]==6 and plan["source_page_scope"]==v6["page_scope"]
    from test_people_portal import onboard
    from test_safe_registers import P
    worker,_=onboard(world,owner,shop["cashier"],"safe-page-worker@example.invalid")
    assigned=worker.get(P+"/daily").json()["plans"][0]
    assert "source_page_scope" not in assigned and all("source_anchor" not in f for f in assigned["fields"])
    observed=worker.post(P+"/observations",{"request_key":key(),"publication_id":plan["id"],"expected_hash":plan["hash"],"expected_business_day":day,"field_index":1,"temperature_tenths":40})
    assert observed.status_code==201,observed.text
    owner_fields=owner.get(A+"/daily").json()["plans"][0]["fields"]
    assert owner_fields[1]["source_anchor"]["page"]==9 and owner_fields[1]["source_anchor"]["source_revision"]==6
    assert owner_fields[1]["observation"]["value"]==40 and owner_fields[0]["observation"] is None
