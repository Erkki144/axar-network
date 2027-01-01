"""Owner staff card -> scoped manager planner, publication and live revocation."""
import time
from datetime import datetime
from zoneinfo import ZoneInfo
import httpx
from playwright.sync_api import expect
from test_server_auth import auth_server,OWNER_PW  # noqa:F401
from axar_pos import auth

def test_owner_staff_rights_control_manager_planning_without_pay_access(browser,auth_server):
    base=auth_server.base;headers=auth_server.owner_headers
    loc=httpx.get(base+"/api/v1/admin/locations",headers=headers).json()["locations"][0]
    def create(path,data):
        r=httpx.post(base+path,headers=headers,json=data);assert r.status_code==201,r.text;return r.json()
    manager=create("/api/v1/admin/staff",{"display_name":"Õiguste juhataja","pin":"8657","roles":[{"role":"manager","location_id":loc["id"]}]})
    worker=create("/api/v1/admin/staff",{"display_name":"Õiguste töötaja","pin":"8658","roles":[{"role":"cashier","location_id":loc["id"]}]})
    job=create("/api/v1/admin/people/positions",{"request_key":"job-permissions-0001","name":"Kokk"})
    pw="synthetic-manager-password-123"
    credentials=httpx.put(base+"/api/v1/admin/staff/"+manager["id"]+"/credentials",headers=headers,
        json={"login":"rightsmanager","password":pw});assert credentials.status_code==200,credentials.text
    secret=credentials.json()["totp_secret"]
    oc=browser.new_context(viewport={"width":1280,"height":900});mc=browser.new_context(viewport={"width":390,"height":844})
    office=oc.new_page();mgr=mc.new_page();errors=[]
    for p in (office,mgr):p.on("pageerror",lambda e:errors.append(str(e)))
    def sign(page,user,password,totp):
        page.goto(base+"/office/");page.fill("#login-tenant","demo");page.fill("#login-user",user);page.fill("#login-password",password);page.fill("#login-totp",totp);page.click("#login-submit")
        expect(page.locator("#today-figures")).to_be_visible()
    sign(office,"owner",OWNER_PW,auth.totp_at(auth_server.env["_TOTP"],int(time.time())//30+1))
    sign(mgr,"rightsmanager",pw,auth.totp_at(secret,int(time.time())//30))
    mgr.click("#office-tab-team-board");expect(mgr.locator("#team-results")).to_be_visible()
    expect(mgr.locator("#team-plan-new")).to_have_count(0)
    office.click("#office-tab-staff");office.fill("#staff-search","Õiguste juhataja")
    office.locator('li[data-staff="'+manager["id"]+'"]').get_by_role("button",name="Õigused",exact=True).click()
    office.get_by_role("button",name="Koostab graafikut",exact=True).click()
    office.fill("#people-right-reason","Sünteetiline koostamise õigus");office.click("#people-right-save")
    expect(office.get_by_text("Õigused salvestatud.",exact=False)).to_be_visible()
    mgr.click("#team-refresh");mgr.click("#team-plan-new")
    mgr.select_option("#team-plan-staff",worker["id"]);mgr.select_option("#team-plan-job",job["id"])
    day=mgr.locator("#team-date").input_value()
    mgr.fill("#team-plan-start",day+"T09:00");mgr.fill("#team-plan-end",day+"T10:00")
    expect(mgr.locator("#team-plan-status option[value=approved]")).to_have_count(0)
    mgr.click("#team-plan-save");expect(mgr.locator("#team-results")).to_contain_text("Mustand")
    office.get_by_role("button",name="Koostab ja avaldab",exact=True).click()
    office.fill("#people-right-reason","Sünteetiline avaldamise õigus");office.click("#people-right-save")
    expect(office.get_by_text("Õigused salvestatud.",exact=False)).to_be_visible()
    mgr.click("#team-refresh");mgr.get_by_role("button",name="Muuda vahetust",exact=True).click()
    mgr.select_option("#team-plan-status","approved");mgr.click("#team-plan-save")
    expect(mgr.locator("#team-results")).to_contain_text("Avaldatud")
    expect(mgr.locator("#office-tab-people-costs")).to_have_count(0)
    mgr.fill("#office-search","päevatulemus")
    expect(mgr.locator("#office-search-hits")).to_contain_text("ei leitud midagi")
    mgr.fill("#office-search","personal")
    expect(mgr.locator("#office-search-hits")).to_contain_text("Meeskond")
    expect(mgr.locator("#office-search-hits")).not_to_contain_text("Tööaeg ja töötasu")
    mgr.keyboard.press("Escape")
    office.get_by_role("button",name="Ainult vaatab",exact=True).click()
    office.fill("#people-right-reason","Sünteetiline õiguse eemaldamine");office.click("#people-right-save")
    expect(office.get_by_text("Õigused salvestatud.",exact=False)).to_be_visible()
    mgr.click("#team-refresh");expect(mgr.locator("#team-plan-new")).to_have_count(0)
    expect(mgr.get_by_role("button",name="Muuda vahetust",exact=True)).to_have_count(0)
    assert mgr.locator("#office-body").evaluate("(e)=>e.scrollWidth<=e.clientWidth")
    assert not errors,errors;oc.close();mc.close()
