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
