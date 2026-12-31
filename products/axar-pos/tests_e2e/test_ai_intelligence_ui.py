"""Actual Office browser; externally disabled, deterministic reads remain usable."""
import json
import time
import uuid
import httpx
from playwright.sync_api import expect
from held import has_come
from test_server_auth import auth_server, OWNER_PW  # noqa:F401
from axar_pos import auth


def _seed_stock(srv,remember=False):
    h=srv.owner_headers; b=srv.base
    loc=httpx.get(b+"/api/v1/admin/locations",headers=h).json()["locations"][0]["id"]
    def post(path,body,code=201):
        r=httpx.post(b+path,headers=h,json=body);assert r.status_code==code,r.text;return r.json()
    wh=post("/api/v1/inventory/warehouses",{"location_id":loc,"code":"AI-W1","name":"AI näidisladu","is_default":False})
    item=post("/api/v1/inventory/items",{"sku":"AI-POT","name":"Näidiskartul","kind":"ingredient","uom":"kg"})
    supplier=post("/api/v1/inventory/suppliers",{"code":"AI-SUP","name":"Näidistarnija"})
    day=httpx.get(b+"/api/v1/admin/today",headers=h).json()["business_date"]
    doc=post("/api/v1/inventory/documents",{"supplier_id":supplier["id"],"doc_type":"delivery_note",
        "doc_no":"AI-demo-receipt","doc_date":day,"warehouse_id":wh["id"],
        "lines":[{"item_id":item["id"],"qty_micro":10000000,"net_cents":5000,"vat_rate_bp":2400,
                  "supplier_name":"Näidiskartul","remember_name":remember}]})
    r=httpx.post(b+"/api/v1/inventory/documents/"+doc["id"]+"/post",headers=h)
    assert r.status_code==200,r.text
    # A recorded real sale; no provider or business values mocked.
    enrolled=httpx.post(b+"/api/v1/auth/devices/enroll",json={"code":srv.enroll_code()})
    assert enrolled.status_code==201,enrolled.text
    dev=enrolled.json()["device_token"]
    logged=httpx.post(b+"/api/v1/auth/pin-login",headers={"X-Device-Token":dev},json={"pin":"4829"})
    assert logged.status_code==200,logged.text
    till_h={"X-Device-Token":dev,"Authorization":"Bearer "+logged.json()["token"]}
    register=httpx.get(b+"/api/v1/auth/me",headers=till_h).json()["register_id"]
    cash=httpx.post(b+"/api/v1/drawer/open",headers=till_h,json={"register_id":register,"opening_float_cents":5000})
    assert cash.status_code==201,cash.text
    product=next(r for r in httpx.get(b+"/api/v1/products",headers=till_h).json() if r["name"]=="Kohv")
    sale=httpx.post(b+"/api/v1/sales/cash",headers={**till_h,"Idempotency-Key":str(uuid.uuid4())},
         json={"register_id":register,"tendered_cents":500,"lines":[{"product_id":product["id"],"quantity":1}]})
    assert sale.status_code==201,sale.text
    return wh["id"]


def test_ai_owner_office_local_stock_and_unknown_profit_and_stale_query(browser,auth_server):
    wh=_seed_stock(auth_server)
    ctx=browser.new_context(viewport={"width":390,"height":844})
    page=ctx.new_page();errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.goto(auth_server.base+"/office/")
    page.fill("#login-tenant","demo");page.fill("#login-user","owner");page.fill("#login-password",OWNER_PW)
    page.fill("#login-totp",auth.totp_at(auth_server.env["_TOTP"],int(time.time())//30+1))
    page.click("#login-submit");expect(page.locator("#today-figures")).to_be_visible()
    page.click("#office-tab-intelligence")
    expect(page.locator("#ai-provider-status")).to_contain_text("välisühendus on väljas")
    expect(page.locator("#ai-question")).to_be_disabled();expect(page.locator("#ai-ask")).to_be_disabled()
    page.locator("#ai-filters-toggle summary").click()
    page.select_option("#ai-warehouse",str(wh))
    page.fill("#ai-stock-query","Näidiskartul")
    page.click("#ai-read-stock")
    expect(page.locator("#ai-output")).to_contain_text("Näidiskartul")
    expect(page.locator("#ai-output")).to_contain_text("10 kg")
    expect(page.locator("#ai-output")).to_contain_text("50,00 €")
    page.locator("#ai-filters-toggle summary").click()
    page.screenshot(path="/tmp/AXAR-INTELLIGENCE-stock-mobile.png",full_page=True)
    page.click("#ai-read-site_result")
    expect(page.locator("#ai-output h3")).to_have_text("Müügikoha tulemus")
    expect(page.locator("#ai-output")).to_contain_text("Andmed puuduvad")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1")
    # Delay the actual first stock response; a later selection must not be
    # overwritten by its stale result. No mocked business values.
    held=[]
    def intercept(route):
        if route.request.post_data_json["tool"]=="stock":
            held.append((route,route.fetch()))
            return
        route.continue_()
    page.route("**/api/v1/admin/ai/read",intercept)
    page.click("#ai-read-stock");has_come(page,held)
    page.click("#ai-read-sales")
    expect(page.locator("#ai-output h3")).to_have_text("Müük kokku")
    expect(page.locator("#ai-output")).to_contain_text("2,50 €")
    expect(page.locator("#ai-output meter")).to_be_visible()
    for route,response in held:route.fulfill(response=response)
    expect(page.locator("#ai-output h3")).to_have_text("Müük kokku")
    page.unroute("**/api/v1/admin/ai/read",intercept)
    # Simulate enabled provider on the browser boundary only. The actual
    # read endpoint still goes through real authenticated AXAR, not a mock.
    page.route("**/api/v1/admin/ai/status",lambda r:r.fulfill(response=r.fetch(),json={
        "provider":"openai","external_enabled":True,"business_date":None}))
    def model_plan(route):
        assert route.request.post_data_json=={"question":"Kui palju kartulit on laos?"}
        route.fulfill(json={"tool":"stock","arguments":{"warehouse_id":wh,"item_query":"Näidiskartul"}})
    page.route("**/api/v1/admin/ai/plan",model_plan)
    page.click("#office-tab-today");page.click("#office-tab-intelligence")
    expect(page.locator("#ai-question")).to_be_enabled()
    page.fill("#ai-question","Kui palju kartulit on laos?");page.click("#ai-ask")
    expect(page.locator("#ai-output")).to_contain_text("10 kg")
    assert not errors,errors
    page.screenshot(path="/tmp/AXAR-INTELLIGENCE-mobile.png",full_page=True)
    ctx.close()


def test_real_mobile_source_upload_review_and_ordinary_draft(browser,auth_server):
    import base64
    import hashlib
    wh=_seed_stock(auth_server);srv=auth_server
    ctx=browser.new_context(viewport={"width":390,"height":844})
    page=ctx.new_page();errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.route("**/ocr-local/manifest.json",lambda r:r.fulfill(status=404,body="not installed"));page.goto(srv.base+"/office/")
    page.fill("#login-tenant","demo");page.fill("#login-user","owner");page.fill("#login-password",OWNER_PW)
    page.fill("#login-totp",auth.totp_at(srv.env["_TOTP"],int(time.time())//30+1))
    page.click("#login-submit");expect(page.locator("#today-figures")).to_be_visible()
    page.click("#office-tab-intelligence")
    page.locator("#ai-source-review > summary").click()
    expect(page.locator("#source-file")).to_be_enabled()
    # Render a real synthetic note into a PNG, not a mock OCR result.
    note=ctx.new_page();note.set_viewport_size({"width":680,"height":350})
    note.set_content("""<html><body style="font:22px Arial;padding:25px;color:#182321">
       <h2>SAATELEHT · NÄIDIS</h2><p>Näidistarnija · PHOTO-SYNTHETIC · 10.03.2026</p>
       <hr><p>Näidiskartul | 10 000 g | 50,00 € | KM 24%</p>
       <p>Transport 0,00 €</p><p><strong>Neto kokku 50,00 €</strong></p></body></html>""")
    raw=note.screenshot();note.close()
    page.locator("#source-file").set_input_files({"name":"synthetic-receipt.png","mimeType":"image/png","buffer":raw})
    expect(page.locator("#source-picture")).to_contain_text(hashlib.sha256(raw).hexdigest()[:12])
    expect(page.locator("#source-image-preview")).to_be_visible()
    assert page.locator("#source-image-preview").evaluate("(c)=>c.width>100 && c.getContext('2d').getImageData(10,10,1,1).data[3]===255")
    page.select_option("#source-supplier",label="Näidistarnija · AI-SUP")
    page.select_option("#source-warehouse",str(wh))
    for selector,text in {"#source-no":"PHOTO-SYNTHETIC","#source-date":"2026-03-10","#source-net":"50,00",
        "#source-freight":"0,00","#source-raw-1":"Näidiskartul 10000 g 50,00 24%","#source-name-1":"Näidiskartul",
        "#source-qty-1":"10000","#source-value-1":"50,00","#source-vat-1":"24"}.items():page.fill(selector,text)
    page.select_option("#source-unit-1","g")
    page.click("#source-preview")
    expect(page.locator("#source-message")).to_contain_text("Summad kontrollitud")
    expect(page.locator("#source-lines")).to_contain_text("10 kg")
    page.click("#source-find-1")
    page.select_option("#source-item-1",label="Näidiskartul · AI-POT · kg")
    page.check("#source-row-confirm-1")
    page.select_option("#source-recover-1","yes")
    page.click("#source-prepare")
    expect(page.locator("#source-selection")).to_contain_text("Näidiskartul · AI-POT · 10 kg")
    expect(page.locator("#source-save")).to_be_disabled()
    page.check("#source-confirm")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1")
    import os
    if os.getenv("AXAR_SOURCE_SCREENSHOT"):
        page.set_viewport_size({"width":1080,"height":920})
        page.locator("#ai-source-review").screenshot(path=os.environ["AXAR_SOURCE_SCREENSHOT"])
        page.set_viewport_size({"width":390,"height":844})
    with page.expect_response(lambda r:r.url.endswith("/api/v1/admin/ai/receiving/archive")) as saved:
        page.click("#source-save")
    assert saved.value.status==201,saved.value.text()
    out=saved.value.json();expect(page.locator("#source-message")).to_contain_text("Originaal salvestatud")
    assert out["status"]=="draft" and out["source_sha256"]==hashlib.sha256(raw).hexdigest()
    d=out["document_id"];h=srv.owner_headers;b=srv.base
    expect(page.locator("#source-archive-results")).to_contain_text("PHOTO-SYNTHETIC")
    # Go away and reopen; the archive lookup is persisted, not local UI state.
    page.click("#office-tab-today");page.click("#office-tab-intelligence")
    page.locator("#ai-source-review > summary").click()
    page.fill("#source-archive-no","PHOTO-SYNTHETIC")
    page.click("#source-archive-find")
    expect(page.locator("#source-archive-results")).to_contain_text("PHOTO-SYNTHETIC")
    with page.expect_download() as downloaded:
        page.click("#source-download-"+d)
    with open(downloaded.value.path(),"rb") as f:assert f.read()==raw
    response=httpx.get(b+f"/api/v1/admin/ai/receiving/sources/{d}/original",headers=h)
    assert response.content==raw
    doc=httpx.get(b+f"/api/v1/inventory/documents/{d}",headers=h).json()
    assert doc["status"]=="draft" and doc["review"] and doc["lines"][0]["qty_micro"]==10000000
    assert httpx.post(b+f"/api/v1/inventory/documents/{d}/post",headers=h).status_code==422
    # The same source is discoverable after a correction creates a new ordinary draft.
    replacement=out["evidence"]["draft"];replacement["replaces_document_id"]=d;replacement["doc_no"]="PHOTO-CORRECTED"
    replacement["paper_net_cents"]=4500;replacement["lines"][0]["qty_micro"]=9000000;replacement["lines"][0]["net_cents"]=4500
    corrected=httpx.post(b+"/api/v1/inventory/documents",headers=h,json=replacement)
    assert corrected.status_code==201,corrected.text
    d2=corrected.json()["id"]
    page.fill("#source-archive-no","PHOTO-CORRECTED");page.click("#source-archive-find")
    expect(page.locator("#source-archive-results")).to_contain_text("Varasemale dokumendiversioonile".lower(),ignore_case=True)
    with page.expect_download() as downloaded:page.click("#source-download-"+d2)
    with open(downloaded.value.path(),"rb") as f:assert f.read()==raw
    stock=httpx.get(b+"/api/v1/inventory/stock",headers=h).json()
    assert sum(r["qty_micro"] for r in stock if r["warehouse_id"]==wh)==10000000
    assert not errors,errors
    ctx.close()


def test_pasted_text_prefills_suggestions_and_corrected_values_are_audited(browser,auth_server):
    import base64
    wh=_seed_stock(auth_server);srv=auth_server
    ctx=browser.new_context(viewport={"width":390,"height":844})
    page=ctx.new_page();page.route("**/ocr-local/manifest.json",lambda r:r.fulfill(status=404,body="not installed"));page.goto(srv.base+"/office/")
    page.fill("#login-tenant","demo");page.fill("#login-user","owner");page.fill("#login-password",OWNER_PW)
    page.fill("#login-totp",auth.totp_at(srv.env["_TOTP"],int(time.time())//30+1))
    page.click("#login-submit");expect(page.locator("#today-figures")).to_be_visible()
    page.click("#office-tab-intelligence");page.locator("#ai-source-review > summary").click()
    expect(page.locator("#source-file")).to_be_enabled()
    note=ctx.new_page();note.set_viewport_size({"width":600,"height":250})
    note.set_content("<h1>SAATELEHT · NÄIDIS</h1><p>Näidiskartul | 9000 g | 45,00 €</p>")
    raw=note.screenshot();note.close()
    page.locator("#source-file").set_input_files({"name":"synthetic.png","mimeType":"image/png","buffer":raw})
    expect(page.locator("#source-image-preview")).to_be_visible()
    page.select_option("#source-supplier",label="Näidistarnija · AI-SUP")
    page.select_option("#source-warehouse",str(wh))
    page.locator("#source-text-import summary").click()
    text="SAATELEHT nr OCR-CORRECT\nKuupäev 2026-03-10\nNäidiskartul 10000 g 50,00 24%\nAadress (mitte kaubarida)\nTransport neto 0,00\nNeto kokku 50,00"
    page.fill("#source-ocr-text",text);page.click("#source-parse-text")
    expect(page.locator("#source-no")).to_have_value("OCR-CORRECT")
    expect(page.locator("#source-qty-1")).to_have_value("10000")
    expect(page.locator("#source-ocr-unresolved")).to_contain_text("Aadress")
    page.fill("#source-qty-1","9000");page.fill("#source-value-1","45,00");page.fill("#source-net","45,00")
    page.click("#source-preview")
    expect(page.locator("#source-message")).to_contain_text("Selgita või lisa")
    page.fill("#source-ocr-resolution","Aadress ei ole kaubarida; originaalilt kontrollitud 9000 g ja 45 eurot.")
    page.click("#source-preview")
    expect(page.locator("#source-message")).to_contain_text("Summad kontrollitud")
    expect(page.locator("#source-item-1")).to_contain_text("Soovitus: Näidiskartul")
    expect(page.locator("#source-item-1")).to_have_value("")
    expect(page.locator("#source-row-confirm-1")).not_to_be_checked()
    page.select_option("#source-item-1",label="Soovitus: Näidiskartul · AI-POT · kg")
    page.check("#source-row-confirm-1");page.select_option("#source-recover-1","yes")
    page.click("#source-prepare");expect(page.locator("#source-selection")).to_contain_text("9 kg")
    expect(page.locator("#source-save")).to_be_disabled()
    page.check("#source-confirm")
    with page.expect_response(lambda r:r.url.endswith("/api/v1/admin/ai/receiving/archive")) as saved:page.click("#source-save")
    assert saved.value.status==201,saved.value.text()
    out=saved.value.json();e=out["evidence"]["review"]["extraction"]
    assert e["ocr_text"]==text and e["lines"][0]["source_text"]=="Näidiskartul 10000 g 50,00 24%"
    assert e["lines"][0]["quantity"]=="9000" and e["lines"][0]["net_cents"]==4500
    assert out["evidence"]["selection"][0]["qty_micro"]==9000000
    assert out["status"]=="draft"
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1")
    ctx.close()


def test_exact_known_rows_can_be_confirmed_together_but_suggestions_cannot(browser,auth_server):
    wh=_seed_stock(auth_server,remember=True);srv=auth_server
    r=httpx.post(srv.base+"/api/v1/inventory/items",headers=srv.owner_headers,json={"sku":"AI-MILK","name":"Näidispiim","kind":"ingredient","uom":"l"})
    assert r.status_code==201,r.text
    ctx=browser.new_context(viewport={"width":390,"height":844})
    page=ctx.new_page();page.route("**/ocr-local/manifest.json",lambda r:r.fulfill(status=404,body="not installed"));page.goto(srv.base+"/office/")
    page.fill("#login-tenant","demo");page.fill("#login-user","owner");page.fill("#login-password",OWNER_PW)
    page.fill("#login-totp",auth.totp_at(srv.env["_TOTP"],int(time.time())//30+1))
    page.click("#login-submit");expect(page.locator("#today-figures")).to_be_visible()
    page.click("#office-tab-intelligence");page.locator("#ai-source-review > summary").click()
    expect(page.locator("#source-file")).to_be_enabled()
    note=ctx.new_page();note.set_content("<h1>NÄIDIS</h1><p>Näidiskartul 10 kg, 50 €</p><p>Näidispiim 2 l, 5 €</p>")
    raw=note.screenshot();note.close()
    page.locator("#source-file").set_input_files({"name":"bulk.png","mimeType":"image/png","buffer":raw})
    expect(page.locator("#source-image-preview")).to_be_visible()
    page.select_option("#source-supplier",label="Näidistarnija · AI-SUP")
    page.select_option("#source-warehouse",str(wh))
    page.locator("#source-text-import > summary").click()
    page.fill("#source-ocr-text","SAATELEHT nr BULK\nKuupäev 2026-03-10\nNäidiskartul 10 kg 50,00 24%\nNäidispiim 2 l 5,00 24%\nTransport neto 0,00\nNeto kokku 55,00")
    page.click("#source-parse-text")
    expect(page.locator("#source-name-2")).to_have_value("Näidispiim")
    page.click("#source-preview");expect(page.locator("#source-message")).to_contain_text("Summad kontrollitud")
    assert page.locator("#source-item-1").input_value()!=""
    expect(page.locator("#source-item-2")).to_have_value("")
    expect(page.locator("#source-row-confirm-1")).not_to_be_checked()
    page.select_option("#source-bulk-vat","yes");page.click("#source-bulk-vat-apply")
    page.click("#source-bulk-known")
    expect(page.locator("#source-row-confirm-1")).to_be_checked()
    expect(page.locator("#source-row-confirm-2")).not_to_be_checked()
    page.select_option("#source-item-2",label="Soovitus: Näidispiim · AI-MILK · l")
    page.check("#source-row-confirm-2");page.check("#source-remember-2")
    page.click("#source-prepare");expect(page.locator("#source-selection")).to_contain_text("Näidispiim · AI-MILK · 2 l")
    page.check("#source-confirm")
    with page.expect_response(lambda r:r.url.endswith("/api/v1/admin/ai/receiving/archive")) as saved:page.click("#source-save")
    assert saved.value.status==201,saved.value.text()
    out=saved.value.json();assert [x["name"] for x in out["evidence"]["learned_changes"]]==["Näidispiim"]
    ctx.close()


def test_local_browser_ocr_photo_prefill_without_external_network(browser,auth_server):
    import os
    from pathlib import Path
    import pytest
    if os.getenv("AXAR_TEST_LOCAL_OCR")!="1":
        pytest.skip("optional local OCR assets: run scripts/install_local_ocr.py and AXAR_TEST_LOCAL_OCR=1")
    assert (Path(__file__).resolve().parents[1]/"axar_pos/ocr_assets/manifest.json").is_file()
    wh=_seed_stock(auth_server,remember=True);srv=auth_server
    ctx=browser.new_context(viewport={"width":390,"height":844});urls=[];archives=[]
    ctx.on("request",lambda req:(urls.append(req.url),archives.append(req.url) if req.url.endswith("/receiving/archive") else None))
    page=ctx.new_page();errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
    response=page.goto(srv.base+"/office/");assert "wasm-unsafe-eval" not in response.headers["content-security-policy"]
    page.fill("#login-tenant","demo");page.fill("#login-user","owner");page.fill("#login-password",OWNER_PW)
    page.fill("#login-totp",auth.totp_at(srv.env["_TOTP"],int(time.time())//30+1))
    page.click("#login-submit");expect(page.locator("#today-figures")).to_be_visible()
    page.click("#office-tab-intelligence");page.locator("#ai-source-review > summary").click()
    expect(page.locator("#source-file")).to_be_enabled()
    note=ctx.new_page();note.set_viewport_size({"width":1080,"height":510})
    note.set_content("""<html><body style="font:38px Arial;padding:30px;color:black;background:white;line-height:1.55">
    <strong>SAATELEHT</strong><br>NR: OCR-TEST-1001<br>Kuupäev: 10.03.2026<br>
    Näidiskartul | 10000 | g | 50,00 | 24%<br>Transport neto: 0,00<br>NETO KOKKU: 50,00</body></html>""")
    raw=note.screenshot();note.close()
    page.locator("#source-file").set_input_files({"name":"synthetic-ocr.png","mimeType":"image/png","buffer":raw})
    expect(page.locator("#source-image-preview")).to_be_visible()
    # Automatic recognition starts on photo upload; selecting supplier while OCR
    # runs must not discard the result as an unrelated form edit.
    page.select_option("#source-supplier",label="Näidistarnija · AI-SUP")
    page.select_option("#source-warehouse",str(wh))
    expect(page.locator("#source-ocr-text")).not_to_have_value("",timeout=45000)
    expect(page.locator("#source-no")).to_have_value("OCR-TEST-1001",timeout=10000)
    expect(page.locator("#source-qty-1")).to_have_value("10000")
    expect(page.locator("#source-unit-1")).to_have_value("g")
    expect(page.locator("#source-value-1")).to_have_value("50,00")
    expect(page.locator("#source-row-confirm-1")).not_to_be_checked()
    assert not archives and not [u for u in urls if u.startswith(("http:","https:")) and not u.startswith(srv.base+"/")]
    page.click("#source-preview");expect(page.locator("#source-message")).to_contain_text("Summad kontrollitud")
    assert page.locator("#source-item-1").input_value()!=""
    page.select_option("#source-bulk-vat","yes");page.click("#source-bulk-vat-apply")
    page.click("#source-bulk-known");expect(page.locator("#source-row-confirm-1")).to_be_checked()
    page.click("#source-prepare");expect(page.locator("#source-selection")).to_contain_text("10 kg")
    page.check("#source-confirm")
    with page.expect_response(lambda r:r.url.endswith("/api/v1/admin/ai/receiving/archive")) as saved:page.click("#source-save")
    assert saved.value.status==201,saved.value.text()
    out=saved.value.json();assert out["status"]=="draft" and out["evidence"]["selection"][0]["qty_micro"]==10000000
    e=out["evidence"]["review"]["extraction"];assert e["initial_ocr_text"]==e["ocr_text"] and "OCR-TEST-1001" in e["ocr_text"]
    assert httpx.get(srv.base+f"/api/v1/admin/ai/receiving/sources/{out['document_id']}/original",headers=srv.owner_headers).content==raw
    assert httpx.post(srv.base+f"/api/v1/inventory/documents/{out['document_id']}/post",headers=srv.owner_headers).status_code==422
    assert len(archives)==1
    assert not errors,errors
    ctx.close()
