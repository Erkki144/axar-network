"""Actual till clock -> review-capable manager -> separate approval-capable manager."""
import time,uuid
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
import httpx
from playwright.sync_api import expect
from test_server_auth import auth_server,till,login  # noqa:F401
from axar_pos import auth

def test_manager_time_permissions_two_distinct_mobile_workflows(browser,auth_server,till):
    base=auth_server.base;headers=auth_server.owner_headers;sid=auth_server.staff["Kati"]
    loc=httpx.get(base+"/api/v1/admin/locations",headers=headers).json()["locations"][0]
    def create(path,data):
        r=httpx.post(base+path,headers=headers,json=data);assert r.status_code==201,r.text;return r.json()
    pw="synthetic-manager-password-123"
    profiles=[]
    for name,pin,login_name,cap in (("Tööaja ülevaataja","8631","review-manager","attendance_review"),("Tööaja kinnitaja","8632","approve-manager","attendance_approve")):
        person=create("/api/v1/admin/staff",{"display_name":name,"pin":pin,"roles":[{"role":"manager","location_id":loc["id"]}]})
        secret=httpx.put(base+"/api/v1/admin/staff/"+person["id"]+"/credentials",headers=headers,json={"login":login_name,"password":pw}).json()["totp_secret"]
        url=base+"/api/v1/admin/staff/"+person["id"]+"/people-access"
        original=httpx.get(url,headers=headers).json()
        result=httpx.put(url,headers=headers,json={"request_key":str(uuid.uuid4()),"expected_revision":0,
            "expected_staff_version":original["staff_version"],"rules":[{"location_id":loc["id"],cap:"allow"}],"note":"Synthetic time authority"})
        assert result.status_code==200,result.text;profiles.append((login_name,secret))
    now=datetime.now(ZoneInfo("Europe/Tallinn")).replace(microsecond=0)
    create("/api/v1/admin/people/terms",{"request_key":str(uuid.uuid4()),"staff_id":sid,"effective_at":(now-timedelta(hours=1)).isoformat(),
        "kind":"hourly","gross_cents":6000,"employer_cost_bp":10000})
    create("/api/v1/admin/people/work",{"request_key":str(uuid.uuid4()),"staff_id":sid,"location_id":loc["id"],"position":"Kokk","create_position":True,
        "kind":"plan","status":"approved","starts_at":(now-timedelta(minutes=1)).isoformat(),"ends_at":(now+timedelta(hours=1)).isoformat()})
    login(till,"Kati","4829");till.locator('[data-mode="manager"]').click()
    till.click("#clock-start");expect(till.locator("#clock-end")).to_be_visible()
    till.wait_for_timeout(1200);till.click("#clock-end");expect(till.locator("#clock-start")).to_be_visible()
    contexts=[];pages=[]
    for login_name,secret in profiles:
        ctx=browser.new_context(viewport={"width":390,"height":844});contexts.append(ctx);page=ctx.new_page();pages.append(page)
        page.goto(base+"/office/");page.fill("#login-tenant","demo");page.fill("#login-user",login_name);page.fill("#login-password",pw)
        page.fill("#login-totp",auth.totp_at(secret,int(time.time())//30));page.click("#login-submit");expect(page.locator("#today-figures")).to_be_visible()
        page.click("#office-tab-team-board");page.click("#team-clock-load")
    reviewer,approver=pages
    expect(reviewer.get_by_role("button",name="Loo tööaja mustand")).to_be_visible()
    expect(reviewer.get_by_role("button",name="Kinnita täpselt see tööaeg")).to_have_count(0)
    reviewer.get_by_role("button",name="Loo tööaja mustand").click()
    expect(reviewer.locator("#team-clock-review")).to_contain_text("Kinnitamise ootel")
    approver.click("#team-clock-load")
    expect(approver.get_by_role("button",name="Kinnita täpselt see tööaeg")).to_be_visible()
    expect(approver.get_by_role("button",name="Loo tööaja mustand")).to_have_count(0)
    approver.get_by_role("button",name="Kinnita täpselt see tööaeg").click()
    expect(approver.locator("#team-clock-review")).to_contain_text("Kinnitatud")
    for page in pages:
        expect(page.locator("#office-tab-people-costs")).to_have_count(0)
        assert page.locator("#office-body").evaluate("(e)=>e.scrollWidth<=e.clientWidth")
    for ctx in contexts:ctx.close()
