"""Owner names a template; no live grants until separate person save."""
import time
import httpx
from playwright.sync_api import expect
from test_server_auth import auth_server,OWNER_PW  # noqa:F401
from axar_pos import auth

def test_named_permission_template_preview_separate_person_save_and_archive(browser,auth_server):
    base=auth_server.base;headers=auth_server.owner_headers
    loc=httpx.get(base+"/api/v1/admin/locations",headers=headers).json()["locations"][0]
    r=httpx.post(base+"/api/v1/admin/staff",headers=headers,json={"display_name":"Mallide juhataja","pin":"8659","roles":[{"role":"manager","location_id":loc["id"]}]})
    assert r.status_code==201,r.text;mid=r.json()["id"]
    ctx=browser.new_context(viewport={"width":1280,"height":900});page=ctx.new_page()
    page.goto(base+"/office/");page.fill("#login-tenant","demo");page.fill("#login-user","owner")
    page.fill("#login-password",OWNER_PW);page.fill("#login-totp",auth.totp_at(auth_server.env["_TOTP"],int(time.time())//30+1))
    page.click("#login-submit");expect(page.locator("#today-figures")).to_be_visible()
    page.click("#office-tab-staff");page.fill("#staff-search","Mallide juhataja")
    page.locator('li[data-staff="'+mid+'"]').get_by_role("button",name="Õigused",exact=True).click()
    page.click("#rights-template-load")
    page.fill("#rights-template-name","Hooajajuht")
    page.select_option("#rights-template-team_view","allow");page.select_option("#rights-template-plan_draft","allow")
    page.click("#rights-template-save")
    expect(page.get_by_text("Mall salvestatud.",exact=False)).to_be_visible()
    page.click("#rights-template-apply")
    expect(page.locator("#people-right-"+str(loc["id"])+"-plan_draft")).to_have_value("allow")
    # Inspect server's employee policy before explicitly saving it.
    url=base+"/api/v1/admin/staff/"+mid+"/people-access"
    assert httpx.get(url,headers=headers).json()["revision"]==0
    page.fill("#people-right-reason","Synthetic template application");page.click("#people-right-save")
    expect(page.get_by_text("Õigused salvestatud.",exact=False)).to_be_visible()
    assert httpx.get(url,headers=headers).json()["locations"][0]["effective"]["plan_draft"]
    page.click("#rights-template-load")
    pick=page.locator("#rights-template-pick")
    pick.select_option(label="Hooajajuht · v1")
    page.uncheck("#rights-template-active");page.click("#rights-template-save")
    expect(page.locator("#rights-template-apply")).to_be_disabled()
    page.click("#rights-template-history");expect(page.get_by_text("v1 · Hooajajuht",exact=False)).to_be_visible()
    assert httpx.get(url,headers=headers).json()["locations"][0]["effective"]["plan_draft"]
    ctx.close()
