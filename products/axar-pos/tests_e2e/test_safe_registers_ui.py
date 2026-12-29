"""Owner publishes exact reviewed SAFE field; employee measures on actual mobile."""
import time
import pytest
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
    worker.locator('[id^="safe-deviation-value-"]').select_option("isolated")
    worker.locator('[id^="safe-deviation-note-"]').fill("Sünteetiline tegelik eraldamine")
    worker.locator('[id^="safe-deviation-save-"]').click()
    expect(worker.get_by_text("Vajab järelmõõtmist")).to_be_visible()
    worker.locator('[id^="safe-deviation-value-"]').fill("4,0")
    worker.locator('[id^="safe-deviation-save-"]').click()
    expect(worker.get_by_text("Ootab sõltumatut ülevaatust")).to_be_visible()
    office.click("#safe-deviations-refresh")
    expect(office.locator('[id^="safe-dev-verify-"]')).to_be_visible()
    office.locator('[id^="safe-dev-note-"]').fill("Sünteetiline sõltumatu ülevaatus")
    office.locator('[id^="safe-dev-verify-"]').click()
    expect(office.locator("#safe-daily")).to_contain_text("Kõrvalekalle · üle vaadatud")
    expect(office.locator("#safe-deviation-queue")).to_contain_text("Lahendamata kõrvalekaldeid ei ole")
    expect(office.locator("#safe-daily")).to_contain_text("8 °C")
    worker.reload();worker.click("#view-safe")
    expect(worker.get_by_text("Sulle määratud lahendamata kõrvalekaldeid ei ole.")).to_be_visible()
    assert worker.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors,errors
    owner_ctx.close();worker_ctx.close()


@pytest.mark.parametrize('role',['employee','owner'])
def test_safe_pending_measurement_preserves_other_actual_input(browser,auth_server,role):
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
    office.locator("#safe-file").set_input_files({"name":"plaan.txt","mimeType":"text/plain","buffer":"Külmiku temperatuur hommikul\nTeise külmiku temperatuur".encode()})
    office.click("#safe-upload");expect(office.locator("#safe-draft")).to_contain_text("vormimustand v1")
    for row in office.locator("#safe-fields .inv-form").all():
        row.get_by_label("Sagedus (kontrolli plaanist)").fill("iga päev")
        row.get_by_label("Piir / tingimus (kontrolli plaanist)").fill("Synthetic range")
    office.click("#safe-save-draft");expect(office.locator("#safe-draft")).to_contain_text("vormimustand v2")
    expect(office.locator("#safe-publish")).to_be_visible()
    for i in range(2):
        office.select_option(f"#safe-assignee-{i}",sid);office.fill(f"#safe-due-{i}","09:00")
        office.fill(f"#safe-min-{i}","2");office.fill(f"#safe-max-{i}","6")
    office.fill("#safe-review-note","Sünteetiline plaani ülevaatus");office.check("#safe-reviewed")
    office.click("#safe-publish");expect(office.locator("#safe-daily")).to_contain_text("Sünteetiline külmikukontroll")
    worker.reload();worker.click("#view-safe");expect(worker.get_by_text("Külmiku temperatuur hommikul",exact=True)).to_be_visible()
    active=worker if role=="employee" else office
    fields=active.locator('[id^="safe-actual-"]' if role=="employee" else '[id^="safe-measure-"]:not([id^="safe-measure-note-"])')
    save=active.locator('[id^="safe-save-"]' if role=="employee" else '[id^="safe-record-"]')
    expect(fields).to_have_count(2)
    first,second=[fields.nth(i).get_attribute("id") for i in range(2)]
    active.fill("#"+first,"8,0");active.fill("#"+second,"4,5")
    held=[]
    def intercept(route):
        if route.request.method=="POST":held.append(route)
        else:route.continue_()
    pattern="**/api/v1/"+("people" if role=="employee" else "admin")+"/safe/observations"
    active.route(pattern,intercept)
    try:
        with active.expect_request(lambda r:r.method=="POST" and r.url.endswith("/safe/observations")):
            save.first.click()
        expect(active.locator("#"+second)).to_be_disabled(timeout=1000)
    finally:
        for route in held:route.continue_()
        active.unroute(pattern,intercept)
    expect(active.get_by_text("Kõrvalekalle · lahendamata")).to_be_visible()
    expect(active.locator("#"+second)).to_have_value("4,5")
    expect(active.locator("#"+second)).to_be_enabled()
    # Correcting the first deviation refreshes both daily and queue views.
    if role=="employee":
        action=active.locator('[id^="safe-deviation-value-"]')
        note=active.locator('[id^="safe-deviation-note-"]')
        action_save=active.locator('[id^="safe-deviation-save-"]')
    else:
        action=active.locator('[id^="safe-dev-action-"]:not([id^="safe-dev-action-save-"])')
        note=active.locator('[id^="safe-dev-note-"]')
        action_save=active.locator('[id^="safe-dev-action-save-"]')
    expect(action).to_be_visible()
    action.select_option("isolated");note.fill("Synthetic correction")
    action_save.click()
    expect(active.get_by_text("Vajab järelmõõtmist")).to_be_visible()
    expect(active.locator("#"+second)).to_have_value("4,5")
    expect(active.locator("#"+second)).to_be_enabled()
    # Failed response must preserve input, and retry records it exactly once.
    held.clear();active.route(pattern,intercept)
    with active.expect_request(lambda r:r.method=="POST" and r.url.endswith("/safe/observations")):
        save.click()
    assert len(held)==1
    held[0].fulfill(status=503,content_type="application/json",body='{"detail":"Synthetic temporary error"}')
    active.unroute(pattern,intercept)
    expect(active.locator("#"+second)).to_be_enabled()
    expect(active.locator("#"+second)).to_have_value("4,5")
    save.click()
    expect(active.get_by_text("4,5 °C",exact=True)).to_be_visible()
    assert not errors,errors
    owner_ctx.close();worker_ctx.close()

@pytest.mark.parametrize('role',['employee','owner'])
@pytest.mark.parametrize('read_kind',['daily','deviations'])
def test_safe_committed_write_failed_refresh_retains_other_input(browser,auth_server,role,read_kind):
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
    office.locator("#safe-file").set_input_files({"name":"plaan.txt","mimeType":"text/plain","buffer":"Külmiku temperatuur hommikul\nTeise külmiku temperatuur".encode()})
    office.click("#safe-upload");expect(office.locator("#safe-draft")).to_contain_text("vormimustand v1")
    for row in office.locator("#safe-fields .inv-form").all():
        row.get_by_label("Sagedus (kontrolli plaanist)").fill("iga päev")
        row.get_by_label("Piir / tingimus (kontrolli plaanist)").fill("Synthetic range")
    office.click("#safe-save-draft");expect(office.locator("#safe-draft")).to_contain_text("vormimustand v2")
    expect(office.locator("#safe-publish")).to_be_visible()
    for i in range(2):
        office.select_option(f"#safe-assignee-{i}",sid);office.fill(f"#safe-due-{i}","09:00")
        office.fill(f"#safe-min-{i}","2");office.fill(f"#safe-max-{i}","6")
    office.fill("#safe-review-note","Sünteetiline plaani ülevaatus");office.check("#safe-reviewed")
    office.click("#safe-publish");expect(office.locator("#safe-daily")).to_contain_text("Sünteetiline külmikukontroll")
    worker.reload();worker.click("#view-safe");expect(worker.get_by_text("Külmiku temperatuur hommikul",exact=True)).to_be_visible()
    active=worker if role=="employee" else office
    fields=active.locator('[id^="safe-actual-"]' if role=="employee" else '[id^="safe-measure-"]:not([id^="safe-measure-note-"])')
    save=active.locator('[id^="safe-save-"]' if role=="employee" else '[id^="safe-record-"]')
    expect(fields).to_have_count(2)
    first,second=[fields.nth(i).get_attribute("id") for i in range(2)]
    active.fill("#"+first,"8,0");active.fill("#"+second,"4,5")
    # First POST runs against the real synthetic test server. Fail only the
    # immediately subsequent read, then permit the explicit refresh retry.
    daily_pattern="**/api/v1/"+("people" if role=="employee" else "admin")+"/safe/"+read_kind+"*"
    failed=[]
    def intercept_get(route):
        if route.request.method=="GET" and not failed:
            failed.append(True)
            route.fulfill(status=503,content_type="application/json",body='{"detail":"Synthetic read unavailable"}')
        else:route.continue_()
    active.route(daily_pattern,intercept_get)
    with active.expect_response(lambda r:r.request.method=="POST" and r.url.endswith("/safe/observations")) as response:
        save.first.click()
    assert response.value.status==201
    expect(active.locator("#"+second)).to_have_value("4,5")
    retry=active.locator("#safe-refresh-retry" if role=="employee" else "#safe-daily-retry" if read_kind=="daily" else "#safe-deviations-retry")
    expect(retry).to_be_visible()
    expect(active.locator("#"+second)).to_have_value("4,5")
    if role=="employee" or read_kind=="daily":expect(active.locator("#"+second)).to_be_disabled()
    assert failed==[True]
    active.unroute(daily_pattern,intercept_get)
    retry.click()
    expect(active.get_by_text("Kõrvalekalle · lahendamata")).to_be_visible()
    expect(active.locator("#"+second)).to_have_value("4,5")
    expect(active.locator("#"+second)).to_be_enabled()
    save.click()
    expect(active.get_by_text("4,5 °C",exact=True)).to_be_visible()
    assert not errors,errors
    owner_ctx.close();worker_ctx.close()
