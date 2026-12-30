"""Real owner Office: archive synthetic source, generate draft, edit, reopen."""
import time
from playwright.sync_api import expect
from test_server_auth import auth_server, OWNER_PW  # noqa:F401
from axar_pos import auth


def test_safe_original_upload_and_draft_workflow(browser,auth_server):
    ctx=browser.new_context(viewport={"width":390,"height":844},accept_downloads=True)
    page=ctx.new_page();errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.goto(auth_server.base+"/office/")
    page.fill("#login-tenant","demo");page.fill("#login-user","owner");page.fill("#login-password",OWNER_PW)
    page.fill("#login-totp",auth.totp_at(auth_server.env["_TOTP"],int(time.time())//30+1));page.click("#login-submit")
    expect(page.locator("#today-figures")).to_be_visible()
    page.click("#office-tab-safe")
    expect(page.get_by_text("Enesekontrolli dokumendid",exact=True)).to_be_visible()
    page.fill("#safe-title","Sünteetiline enesekontrolliplaan")
    page.fill("#safe-reference","Näidisviide, mitte ametlik kinnitus")
    raw="Külmiku temperatuur hommikul\nPuhastus ja desinfitseerimine\nPartii ja säilivusaeg\n".encode()
    page.locator("#safe-file").set_input_files({"name":"plaan.txt","mimeType":"text/plain","buffer":raw})
    page.click("#safe-upload")
    expect(page.locator("#safe-draft")).to_contain_text("vormimustand v1")
    expect(page.locator("#safe-fields .inv-form")).to_have_count(3)
    expect(page.locator("#safe-preview input")).to_have_count(3)
    expect(page.locator("#safe-preview input").first).to_be_disabled()
    page.locator("#safe-fields .inv-form").first.get_by_label("Välja nimetus").fill("Külmik 1")
    page.locator("#safe-fields .inv-form").first.get_by_label("Sagedus (kontrolli plaanist)").fill("Hommikul")
    page.click("#safe-save-draft")
    expect(page.locator("#safe-draft")).to_contain_text("vormimustand v2")
    expect(page.locator("#safe-preview")).to_contain_text("Külmik 1")
    page.click("#safe-history")
    expect(page.locator("#safe-history-list")).to_contain_text("v1")
    expect(page.locator("#safe-history-list")).to_contain_text("v2")
    with page.expect_download() as downloaded:page.click("#safe-download")
    assert downloaded.value.path().read_bytes()==raw
    page.click("#office-tab-today");page.fill("#office-search","enesekontroll")
    page.locator(".search-hit").filter(has_text="Enesekontroll").click()
    expect(page.locator("#safe-documents")).to_contain_text("Sünteetiline enesekontrolliplaan")
    expect(page.locator("#safe-draft")).to_contain_text("vormimustand v2")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors,errors
    ctx.close()


def test_an_owner_has_the_whole_office_menu_in_sight(browser,auth_server):
    """The demo has no „Enesekontroll“ and no „Tegevuste logi“; a signed-in owner has every view (test_office_tight_ui.py)."""
    ctx=browser.new_context(viewport={"width":1280,"height":800});page=ctx.new_page()
    page.goto(auth_server.base+"/office/")
    page.fill("#login-tenant","demo");page.fill("#login-user","owner");page.fill("#login-password",OWNER_PW)
    page.fill("#login-totp",auth.totp_at(auth_server.env["_TOTP"],int(time.time())//30+1));page.click("#login-submit")
    expect(page.locator("#today-figures")).to_be_visible()
    menu=page.locator("#office-menu");rows=menu.locator("button:visible")
    expect(menu.locator('[id^="office-tab-"], [data-tab]')).to_have_count(33)
    page.click('[data-group="Ladu"]')                     # the longest group
    for height in (720,800,1079,1080):
        page.set_viewport_size({"width":1280,"height":height})
        last=rows.last.bounding_box()
        assert last["y"]+last["height"]<=height,(height,last)
        assert menu.evaluate("m=>m.scrollHeight<=m.clientHeight"),height
        low=page.evaluate("[...document.querySelectorAll('#office-menu button')].filter(b=>b.checkVisibility()).filter(b=>b.offsetHeight<32||b.scrollWidth>b.clientWidth).map(b=>b.textContent)")
        assert not low,(height,low)                       # 32 px for a mouse, no name cut off
    ctx.close()


def _page_review_pdf(count=9):
    """Tiny synthetic PDF; no real authority text or personal data."""
    kids=" ".join(f"{4+2*i} 0 R" for i in range(count))
    objects=[b"<< /Type /Catalog /Pages 2 0 R >>",
             f"<< /Type /Pages /Kids [{kids}] /Count {count} >>".encode(),
             b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i in range(count):
        stream=f"BT /F1 14 Tf 50 700 Td (Temperatuur {i+1}) Tj ET".encode()
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents {5+2*i} 0 R >>".encode())
        objects.append(b"<< /Length "+str(len(stream)).encode()+b" >>\nstream\n"+stream+b"\nendstream")
    raw=b"%PDF-1.4\n";offsets=[]
    for i,o in enumerate(objects,1):
        offsets.append(len(raw));raw+=f"{i} 0 obj\n".encode()+o+b"\nendobj\n"
    end=len(raw);raw+=f"xref\n0 {len(objects)+1}\n0000000000 65535 f \n".encode()
    for off in offsets:raw+=f"{off:010d} 00000 n \n".encode()
    return raw+f"trailer\n<< /Size {len(objects)+1} /Root 1 0 R >>\nstartxref\n{end}\n%%EOF\n".encode()


def test_safe_pdf_page_review_does_not_change_draft(browser,auth_server):
    import os
    ctx=browser.new_context(viewport={"width":390,"height":844})
    page=ctx.new_page();errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
    try:
        page.goto(auth_server.base+"/office/")
        page.fill("#login-tenant","demo");page.fill("#login-user","owner");page.fill("#login-password",OWNER_PW)
        page.fill("#login-totp",auth.totp_at(auth_server.env["_TOTP"],int(time.time())//30+1));page.click("#login-submit")
        expect(page.locator("#today-figures")).to_be_visible()
        page.click("#office-tab-safe");page.fill("#safe-title","Sünteetiline üheksa lehekülge")
        page.locator("#safe-file").set_input_files({"name":"plaan.pdf","mimeType":"application/pdf","buffer":_page_review_pdf()})
        page.click("#safe-upload");expect(page.locator("#safe-draft")).to_contain_text("vormimustand v1")
        initial=page.locator("#safe-fields .inv-form").count()
        page.click("#safe-page-open");review=page.locator("#safe-page-review")
        expect(review.get_by_text("Originaali lehekülgede ülevaatus",exact=True)).to_be_visible()
        if review.get_by_text("Leheküljed 1–8 / 9",exact=False).count():
            expect(review).to_contain_text("Lk 1, rida 1: Temperatuur 1")
            page.click("#safe-page-next");expect(review).to_contain_text("Leheküljed 9–9 / 9")
            expect(review).to_contain_text("Lk 9, rida 1: Temperatuur 9")
            expect(review.locator("#safe-page-next")).to_have_count(0)
            page.click("#safe-page-prev");expect(review).to_contain_text("Leheküljed 1–8 / 9")
        else:
            assert os.getenv("AXAR_EXPECT_SAFE_PDF_READER")!="1",review.inner_text()
            expect(review).to_contain_text("Lehekülgi ei saanud lugeda")
        expect(page.locator("#safe-draft")).to_contain_text("vormimustand v1")
        expect(page.locator("#safe-fields .inv-form")).to_have_count(initial)
        expect(page.locator("#safe-publish")).to_have_count(0)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors,errors
    finally:ctx.close()


def test_safe_pdf_selected_sources_require_review_and_preserve_edits(browser,auth_server):
    import os
    ctx=browser.new_context(viewport={"width":390,"height":844})
    page=ctx.new_page();errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
    try:
        page.goto(auth_server.base+"/office/")
        page.fill("#login-tenant","demo");page.fill("#login-user","owner");page.fill("#login-password",OWNER_PW)
        page.fill("#login-totp",auth.totp_at(auth_server.env["_TOTP"],int(time.time())//30+1));page.click("#login-submit")
        expect(page.locator("#today-figures")).to_be_visible()
        page.click("#office-tab-safe");page.fill("#safe-title","Sünteetiline valitav plaan")
        page.locator("#safe-file").set_input_files({"name":"plaan.pdf","mimeType":"application/pdf","buffer":_page_review_pdf()})
        page.click("#safe-upload");expect(page.locator("#safe-draft")).to_contain_text("vormimustand v1")
        page.click("#safe-page-open");review=page.locator("#safe-page-review")
        expect(review.get_by_text("Originaali lehekülgede ülevaatus",exact=True)).to_be_visible()
        if not review.get_by_text("Leheküljed 1–8 / 9",exact=False).count():
            assert os.getenv("AXAR_EXPECT_SAFE_PDF_READER")!="1",review.inner_text()
            expect(review).to_contain_text("Lehekülgi ei saanud lugeda");return
        page.check("#safe-select-1-1");page.click("#safe-page-next")
        expect(review).to_contain_text("Tühjenda valik",ignore_case=True)
        expect(page.locator("#safe-select-1-1")).to_be_checked()
        page.click("#safe-page-clear");expect(page.locator("#safe-select-1-1")).not_to_be_checked()
        page.click("#safe-page-next");expect(review).to_contain_text("Leheküljed 9–9 / 9")
        page.click("#safe-page-prev");expect(review).to_contain_text("Leheküljed 1–8 / 9")
        page.check("#safe-select-1-1");page.click("#safe-page-select")
        expect(review).to_contain_text("Kinnita uue mustandiversiooni alustamine")
        page.check("#safe-start-pages");page.click("#safe-page-select")
        expect(page.locator("#safe-draft")).to_contain_text("vormimustand v2")
        expect(page.locator("#safe-fields .inv-form")).to_have_count(1)
        expect(page.locator("#safe-draft")).to_contain_text("Valitud 1 allikarida · 3. Ülevaatus: vajalik")
        expect(page.locator("#safe-fields")).to_contain_text("Originaal lk 1, rida 1")
        expect(page.locator("#safe-source-text")).to_have_attribute("readonly","")
        expect(page.locator("#safe-publish")).to_have_count(0)
        page.locator("#safe-fields .inv-form").first.get_by_label("Välja nimetus").fill("Külmik 1")
        page.click("#safe-page-resume");expect(review).to_contain_text("Leheküljed 9–9 / 9")
        page.check("#safe-select-9-1");page.click("#safe-page-select")
        expect(review).to_contain_text("Salvesta esmalt olemasoleva mustandi muudatused")
        expect(page.locator("#safe-fields .inv-form").first.get_by_label("Välja nimetus")).to_have_value("Külmik 1")
        page.click("#safe-save-draft");expect(page.locator("#safe-draft")).to_contain_text("vormimustand v3")
        pattern="**/safe/documents/*/pages?start=9*"
        def temporary_failure(route):route.fulfill(status=503,content_type="application/json",body='{"detail":"Synthetic temporary error"}')
        page.route(pattern,temporary_failure)
        page.click("#safe-page-resume");expect(review.get_by_role("button",name="Proovi uuesti")).to_be_visible()
        expect(page.locator("#safe-page-discard-pending")).to_be_visible()
        page.unroute(pattern,temporary_failure)
        review.get_by_role("button",name="Proovi uuesti").click();expect(review).to_contain_text("Leheküljed 9–9 / 9")
        expect(page.locator("#safe-page-discard-pending")).to_have_count(0)
        expect(page.locator("#safe-select-9-1")).to_be_checked()
        page.fill("#safe-page-review-note","Poolik ülevaatuse põhjendus")
        page.click("#safe-page-select")
        expect(review).to_contain_text("Salvesta esmalt olemasoleva mustandi muudatused")
        expect(page.locator("#safe-page-review-note")).to_have_value("Poolik ülevaatuse põhjendus")
        expect(page.locator("#safe-select-9-1")).to_be_checked()
        page.click("#safe-save-draft")
        expect(page.locator("#safe-draft")).to_contain_text("vormimustand v3")
        expect(page.locator("#safe-page-review-note")).to_have_value("Poolik ülevaatuse põhjendus")
        page.fill("#safe-page-review-note","");page.check("#safe-page-reviewed")
        page.click("#safe-page-select")
        expect(review).to_contain_text("Salvesta esmalt olemasoleva mustandi muudatused")
        expect(page.locator("#safe-page-reviewed")).to_be_checked()
        page.uncheck("#safe-page-reviewed");page.click("#safe-page-select")
        expect(page.locator("#safe-draft")).to_contain_text("vormimustand v4")
        expect(page.locator("#safe-fields .inv-form")).to_have_count(2)
        expect(page.locator("#safe-fields")).to_contain_text("Originaal lk 9, rida 1")
        expect(page.locator("#safe-fields .inv-form").first.get_by_label("Välja nimetus")).to_have_value("Külmik 1")
        expect(page.locator("#safe-publish")).to_have_count(0)
        page.check("#safe-page-reviewed");page.click("#safe-save-draft")
        expect(page.locator("#safe-draft")).to_contain_text("vormimustand v4")
        expect(page.locator("#safe-publish")).to_have_count(0)
        for row in page.locator("#safe-fields .inv-form").all():
            row.get_by_label("Sagedus (kontrolli plaanist)").fill("iga päev")
            row.get_by_label("Piir / tingimus (kontrolli plaanist)").fill("Sünteetiline tingimus")
        page.fill("#safe-page-review-note","Sünteetiline allikate ülevaatus ja valimata lehekülgede põhjendus")
        page.click("#safe-save-draft");expect(page.locator("#safe-draft")).to_contain_text("vormimustand v5")
        expect(page.locator("#safe-publish")).to_be_visible()
        expect(page.locator("#safe-draft")).to_contain_text("Valitud 2 allikarida · 3. Ülevaatus: kasutaja salvestatud")
        for i in range(2):
            page.select_option(f"#safe-assignee-{i}",auth_server.staff["Kati"])
            page.fill(f"#safe-due-{i}","09:00")
            page.fill(f"#safe-min-{i}","2");page.fill(f"#safe-max-{i}","6")
        page.fill("#safe-review-note","Sünteetiline avaldamise kontroll");page.check("#safe-reviewed")
        page.click("#safe-publish")
        daily=page.locator("#safe-daily")
        expect(daily).to_contain_text("Allikas · vorm v5 · lk 9, rida 1")
        actual=daily.locator('[id^="safe-measure-"]:not([id^="safe-measure-note-"])')
        expect(actual).to_have_count(2)
        actual.nth(1).fill("4,0");daily.locator('[id^="safe-record-"]').nth(1).click()
        expect(daily).to_contain_text("4 °C")
        expect(daily).to_contain_text("Allikas · vorm v5 · lk 9, rida 1")
        page.click("#safe-history");expect(page.locator("#safe-history-list")).to_contain_text("v5")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors,errors
    finally:ctx.close()


def test_pending_pdf_selection_can_be_discarded_after_failed_read(browser,auth_server):
    import os
    ctx=browser.new_context(viewport={"width":390,"height":844})
    page=ctx.new_page()
    try:
        page.goto(auth_server.base+"/office/")
        page.fill("#login-tenant","demo");page.fill("#login-user","owner");page.fill("#login-password",OWNER_PW)
        page.fill("#login-totp",auth.totp_at(auth_server.env["_TOTP"],int(time.time())//30+1));page.click("#login-submit")
        expect(page.locator("#today-figures")).to_be_visible()
        page.click("#office-tab-safe");page.fill("#safe-title","Sünteetiline pooleli valik")
        page.locator("#safe-file").set_input_files({"name":"plaan.pdf","mimeType":"application/pdf","buffer":_page_review_pdf()})
        page.click("#safe-upload");expect(page.locator("#safe-draft")).to_contain_text("vormimustand v1")
        page.click("#safe-page-open");review=page.locator("#safe-page-review")
        expect(review.get_by_text("Originaali lehekülgede ülevaatus",exact=True)).to_be_visible()
        if not review.get_by_text("Leheküljed 1–8 / 9",exact=False).count():
            assert os.getenv("AXAR_EXPECT_SAFE_PDF_READER")!="1",review.inner_text()
            expect(review).to_contain_text("Lehekülgi ei saanud lugeda");return
        page.check("#safe-select-1-1");page.click("#safe-save-draft")
        expect(page.locator("#safe-draft")).to_contain_text("vormimustand v2")
        pattern="**/safe/documents/*/pages?start=1*"
        def fail(route):route.fulfill(status=503,content_type="application/json",body='{"detail":"Synthetic temporary error"}')
        page.route(pattern,fail);page.click("#safe-page-resume")
        expect(review.get_by_role("button",name="Proovi uuesti")).to_be_visible()
        page.click("#safe-page-discard-pending")
        expect(page.locator("#safe-page-discard-pending")).to_have_count(0)
        page.unroute(pattern,fail);page.click("#safe-page-open")
        expect(review).to_contain_text("Leheküljed 1–8 / 9")
        expect(page.locator("#safe-select-1-1")).not_to_be_checked()
        page.click("#safe-page-next");expect(review).to_contain_text("Leheküljed 9–9 / 9")
        expect(page.locator("#safe-draft")).to_contain_text("vormimustand v2")
    finally:ctx.close()
