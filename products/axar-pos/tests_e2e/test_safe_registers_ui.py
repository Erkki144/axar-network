"""Owner publishes exact reviewed SAFE field; employee measures on actual mobile."""
import time
from playwright.sync_api import expect
from test_server_auth import auth_server, OWNER_PW  # noqa:F401
from axar_pos import auth


def test_safe_publish_owner_and_employee_mobile_measurement(browser,auth_server):
    owner_ctx=browser.new_context(viewport={"width":1280,"height":900})
    worker_ctx=browser.new_context(viewport={"width":390,"height":844})
    office=owner_ctx.new_page();worker=worker_ctx.new_page();errors=[]
    for page in (office,worker):page.on("pageerror",lambda e: errors.append(str(e)))
    office.goto(auth_server.base+"/office/");office.fill("#login-tenant","demo")
    office.fill("#login-user","owner");office.fill("#login-password",OWNER_PW)
    office.fill("#login-totp",auth.totp_at(auth_server.env["_TOTP"],int(time.time())//30+1));office.click("#login-submit")
    expect(office.locator("#today-figures")).to_be_visible()
    # Existing private employee portal; no SAFE source access is granted.
    sid=auth_server.staff["Kati"]
    office.click("#office-tab-people-costs");office.click("#people-nav-portal");office.select_option("#people-invite-staff",sid)
    office.fill("#people-invite-email","safe-browser@example.invalid");office.click("#people-invite-create")
    link=office.locator("#people-invite-link");expect(link).to_be_visible()
    worker.goto(link.input_value());worker.fill("#password","synthetic-worker-password-123");worker.click("#activate")
    expect(worker.locator("code")).to_be_visible();secret=worker.locator("code").inner_text()
    worker.click("#setup-done");worker.fill("#password","synthetic-worker-password-123")
    worker.fill("#totp",auth.totp_at(secret,int(time.time())//30));worker.click("#login")
    expect(worker.get_by_text("Tere, Kati!")).to_be_visible();worker.click("#view-safe")
    expect(worker.get_by_text("Sulle ei ole täna määratud enesekontrolli ülesandeid.")).to_be_visible()
    office.click("#office-tab-safe")
    office.fill("#safe-title","Sünteetiline külmikukontroll")
    office.locator("#safe-file").set_input_files({"name":"plaan.txt","mimeType":"text/plain","buffer":"Külmiku temperatuur hommikul".encode()})
    office.click("#safe-upload");expect(office.locator("#safe-draft")).to_contain_text("vormimustand v1")
    office.locator("#safe-fields .inv-form").first.get_by_label("Sagedus (kontrolli plaanist)").fill("iga päev")
    office.locator("#safe-fields .inv-form").first.get_by_label("Piir / tingimus (kontrolli plaanist)").fill("Synthetic range")
    office.click("#safe-save-draft");expect(office.locator("#safe-draft")).to_contain_text("vormimustand v2")
    expect(office.locator("#safe-publish")).to_be_visible()
    office.select_option("#safe-assignee-0",sid);office.fill("#safe-due-0","09:00")
    office.fill("#safe-min-0","2");office.fill("#safe-max-0","6")
    office.fill("#safe-review-note","Sünteetiline plaani ülevaatus");office.check("#safe-reviewed")
    office.click("#safe-publish");expect(office.locator("#safe-daily")).to_contain_text("Sünteetiline külmikukontroll")
    worker.reload();worker.click("#view-safe");expect(worker.get_by_text("Külmiku temperatuur hommikul",exact=True)).to_be_visible()
    worker.locator('[id^="safe-actual-"]').fill("8,0");worker.locator('[id^="safe-save-"]').click()
    expect(worker.get_by_text("Kõrvalekalle · lahendamata")).to_be_visible()
    expect(worker.locator('[id^="safe-save-"]')).to_have_count(0)
    office.click("#safe-daily-refresh");expect(office.locator("#safe-daily")).to_contain_text("Kõrvalekalle · lahendamata")
    assert worker.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors,errors
    owner_ctx.close();worker_ctx.close()
