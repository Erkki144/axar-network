"""Actual cashier clock to owner review to existing attendance approval."""
import time,uuid
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
import httpx
from playwright.sync_api import expect
from test_server_auth import auth_server,till,login,OWNER_PW  # noqa:F401
from axar_pos import auth

def test_till_clock_plan_owner_draft_approval_and_employee_own_observation(browser,auth_server,till):
    base=auth_server.base;headers=auth_server.owner_headers;sid=auth_server.staff["Kati"]
    def post(path,data):
        r=httpx.post(base+path,headers=headers,json=data);assert r.status_code==201,r.text;return r.json()
    loc=httpx.get(base+"/api/v1/admin/locations",headers=headers).json()["locations"][0]
    now=datetime.now(ZoneInfo("Europe/Tallinn")).replace(microsecond=0)
    post("/api/v1/admin/people/terms",{"request_key":str(uuid.uuid4()),"staff_id":sid,
        "effective_at":(now-timedelta(hours=1)).isoformat(),"kind":"hourly","gross_cents":6000,"employer_cost_bp":10000})
    post("/api/v1/admin/people/work",{"request_key":str(uuid.uuid4()),"staff_id":sid,"location_id":loc["id"],"position":"Kokk",
        "create_position":True,"kind":"plan","status":"approved","starts_at":(now-timedelta(minutes=1)).isoformat(),"ends_at":(now+timedelta(hours=1)).isoformat()})
    login(till,"Kati","4829")
    till.locator('[data-mode="manager"]').click()
    expect(till.locator("#clock-start")).to_be_visible()
    till.click("#clock-start");expect(till.locator("#clock-break_start")).to_be_visible()
    till.wait_for_timeout(1200);till.click("#clock-break_start");expect(till.locator("#clock-break_end")).to_be_visible()
    till.wait_for_timeout(1200);till.click("#clock-break_end");expect(till.locator("#clock-break_start")).to_be_visible()
    till.wait_for_timeout(1200);till.click("#clock-end");expect(till.locator("#clock-start")).to_be_visible()
    owner_ctx=browser.new_context(viewport={"width":1280,"height":900});office=owner_ctx.new_page()
    office.goto(base+"/office/")
    office.fill("#login-tenant","demo");office.fill("#login-user","owner");office.fill("#login-password",OWNER_PW)
    office.fill("#login-totp",auth.totp_at(auth_server.env["_TOTP"],int(time.time())//30+1));office.click("#login-submit")
    expect(office.locator("#today-figures")).to_be_visible();office.click("#office-tab-people-costs")
    office.click("#people-nav-clock");office.click("#clock-review-refresh")
    expect(office.get_by_text("Ülevaatamata",exact=True)).to_be_visible()
    office.locator('select[id^="clock-break-"]').select_option("unpaid")
    office.get_by_role("button",name="Loo tööaja mustand").click()
    expect(office.locator("#people-work")).to_contain_text("Mustand")
    # Approve only the attendance draft, not the existing schedule.
    row=office.locator("#people-work tr",has_text="Mustand").filter(has_text="Kokk")
    row.get_by_role("button",name="Muuda").click()
    office.select_option("#people-work-status","approved");office.click("#people-work-save")
    expect(office.locator("#people-work")).to_contain_text("Kinnitatud")
    office.click("#people-nav-portal");office.select_option("#people-invite-staff",sid)
    office.fill("#people-invite-email","kati-clock@example.invalid");office.click("#people-invite-create")
    link=office.locator("#people-invite-link");expect(link).to_be_visible()
    worker_ctx=browser.new_context(viewport={"width":390,"height":844});worker=worker_ctx.new_page();worker.goto(link.input_value())
    worker.fill("#password","synthetic-worker-password-123");worker.click("#activate")
    expect(worker.locator("code")).to_be_visible();secret=worker.locator("code").inner_text()
    worker.click("#setup-done");worker.fill("#password","synthetic-worker-password-123")
    worker.fill("#totp",auth.totp_at(secret,int(time.time())//30));worker.click("#login")
    expect(worker.get_by_text("Tere, Kati!")).to_be_visible();worker.click("#view-attendance")
    expect(worker.get_by_text("Kellast registreeritud tõendid")).to_be_visible()
    expect(worker.get_by_text("Kinnitatud",exact=True)).to_be_visible()
    owner_ctx.close();worker_ctx.close()
