"""Location manager's actual phone-friendly operational team board."""
import time,uuid
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
import httpx
from playwright.sync_api import expect
from test_server_auth import auth_server  # noqa:F401
from axar_pos import auth

def test_manager_team_by_location_role_and_employee(browser,auth_server):
    base=auth_server.base;headers=auth_server.owner_headers
    def post(path,data):
        r=httpx.post(base+path,headers=headers,json=data);assert r.status_code==201,r.text;return r.json()
    loc=httpx.get(base+"/api/v1/admin/locations",headers=headers).json()["locations"][0]
    other=post("/api/v1/admin/locations",{"code":"TEAM-OTHER","name":"Teine müügikoht"})
    manager=post("/api/v1/admin/staff",{"display_name":"Vaate juhataja","pin":"8826","roles":[{"role":"manager","location_id":loc["id"]}]})
    pw="synthetic-manager-password-123"
    c=httpx.put(base+"/api/v1/admin/staff/"+manager["id"]+"/credentials",headers=headers,json={"login":"teammanager","password":pw})
    assert c.status_code==200,c.text;secret=c.json()["totp_secret"]
    now=datetime.now(ZoneInfo("Europe/Tallinn")).replace(microsecond=0)
    for where,job,from_,to in [(loc,"Kokk",now,now+timedelta(minutes=30)),(other,"Teise koha saladus",now+timedelta(minutes=31),now+timedelta(minutes=60))]:
        post("/api/v1/admin/people/work",{"request_key":str(uuid.uuid4()),"staff_id":auth_server.staff["Kati"],
            "location_id":where["id"],"position":job,"create_position":True,"kind":"plan","status":"approved",
            "starts_at":from_.isoformat(),"ends_at":to.isoformat()})
    ctx=browser.new_context(viewport={"width":390,"height":844});page=ctx.new_page();errors=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.goto(base+"/office/")
    page.fill("#login-tenant","demo");page.fill("#login-user","teammanager");page.fill("#login-password",pw)
    page.fill("#login-totp",auth.totp_at(secret,int(time.time())//30));page.click("#login-submit")
    expect(page.locator("#office-tab-team-board")).to_be_visible()
    page.click("#office-tab-team-board")
    expect(page.locator("#team-results")).to_contain_text("Kokk")
    expect(page.locator("#team-results")).to_contain_text("Kati")
    expect(page.locator("#team-results")).not_to_contain_text("Teise koha saladus")
    expect(page.locator("#team-location")).not_to_contain_text("Teine müügikoht")
    expect(page.locator("#office-tab-people-costs")).to_have_count(0)
    expect(page.locator("#team-planning")).to_have_count(0)
    page.select_option("#team-group","employees");expect(page.locator("#team-results")).to_contain_text("Kati")
    page.fill("#team-search","does not exist");expect(page.locator("#team-results")).to_contain_text("Ühtegi sobivat töötajat ei leitud.")
    assert page.locator("#office-body").evaluate("(e)=>e.scrollWidth<=e.clientWidth")
    assert not errors,errors;ctx.close()
