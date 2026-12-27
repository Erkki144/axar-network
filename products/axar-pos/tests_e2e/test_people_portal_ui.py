"""Actual Office to worker handoff, mobile viewport, no live email."""
import time
from datetime import datetime
from zoneinfo import ZoneInfo
import httpx
import pytest
from playwright.sync_api import expect
from test_server_auth import auth_server, OWNER_PW  # noqa:F401
from axar_pos import auth


def test_people_employee_phone_invite_publish_change_and_ack(browser,auth_server):
    base=auth_server.base
    first=httpx.get(base+"/api/v1/admin/locations",headers=auth_server.owner_headers).json()["locations"][0]
    place=httpx.post(base+"/api/v1/admin/locations",headers=auth_server.owner_headers,json={"code":"PEOPLE-TIIGER","name":"Tiiger"})
    assert place.status_code==201,place.text
    second=place.json()["id"]
    owner_ctx=browser.new_context(viewport={"width":1280,"height":900})
    worker_ctx=browser.new_context(viewport={"width":390,"height":844})
    office=owner_ctx.new_page();worker=worker_ctx.new_page()
    errors=[]
    for page in (office,worker):page.on("pageerror",lambda e:errors.append(str(e)))
    office.goto(base+"/office/")
    office.fill("#login-tenant","demo");office.fill("#login-user","owner");office.fill("#login-password",OWNER_PW)
    office.fill("#login-totp",auth.totp_at(auth_server.env["_TOTP"],int(time.time())//30+1))
    office.click("#login-submit")
    expect(office.locator("#today-figures")).to_be_visible()
    office.click("#office-tab-people-costs")
    office.click("#people-nav-portal")
    sid=auth_server.staff["Kati"]
    office.select_option("#people-invite-staff",sid)
    office.fill("#people-invite-email","kati@example.invalid")
    office.click("#people-invite-create")
    link=office.locator("#people-invite-link")
    expect(link).to_be_visible()
    worker.goto(link.input_value())
    expect(worker.locator("#email")).to_have_value("kati@example.invalid")
    expect(worker.locator("#company")).to_have_value("demo")
    worker.fill("#password","synthetic-worker-password-123")
    worker.click("#activate")
    expect(worker.locator("code")).to_be_visible()
    secret=worker.locator("code").inner_text()
    worker.click("#setup-done")
    worker.fill("#password","synthetic-worker-password-123")
    worker.fill("#totp",auth.totp_at(secret,int(time.time())//30))
    worker.click("#login")
    expect(worker.get_by_text("Tere, Kati!")).to_be_visible()
    expect(worker.get_by_text("Sel nädalal pole sulle avaldatud vahetusi.")).to_be_visible()
    # Draft remains invisible; explicit owner publication.
    day=office.locator("#people-date").input_value()
    office.click("#people-nav-work");office.select_option("#people-work-staff",sid)
    office.select_option("#people-work-place",str(first["id"]))
    office.fill("#people-work-job","teenindaja")
    office.click("#people-work-job-create")
    expect(office.locator("#people-work-job-create")).to_be_hidden()
    office.fill("#people-work-start",day+"T09:00");office.fill("#people-work-end",day+"T11:00")
    office.click("#people-work-save")
    expect(office.locator("#people-work")).to_contain_text("Mustand")
    worker.reload();expect(worker.get_by_text("Sel nädalal pole sulle avaldatud vahetusi.")).to_be_visible()
    office.locator("#people-work tr",has_text="teenindaja").get_by_role("button",name="Muuda").click()
    office.select_option("#people-work-status","approved")
    office.click("#people-work-save");expect(office.locator("#people-work")).to_contain_text("Avaldatud")
    worker.reload();expect(worker.get_by_text("Sinu avaldatud vahetused")).to_be_visible()
    expect(worker.locator(".shift")).to_have_count(1)
    worker.get_by_role("button",name="Sain vahetusest aru").click()
    expect(worker.locator(".shift .pill")).to_have_text("Kinnitatud")
    office.click("#people-refresh");expect(office.locator("#people-work")).to_contain_text("Töötaja kinnitas")
    office.locator("#people-work tr",has_text="teenindaja").get_by_role("button",name="Muuda").click()
    office.fill("#people-work-job","kokk");office.click("#people-work-job-create");expect(office.locator("#people-work-job-create")).to_be_hidden();office.fill("#people-work-reason","Sünteetiline muudatus")
    office.select_option("#people-work-place",str(second))
    office.fill("#people-work-start",day+"T10:00");office.fill("#people-work-end",day+"T12:00")
    office.click("#people-work-save")
    expect(office.locator("#people-work")).to_contain_text("kokk")
    worker.reload();expect(worker.locator(".shift .pill")).to_have_text("Muudetud")
    expect(worker.locator(".shift")).to_contain_text("Enne:")
    expect(worker.locator(".shift")).to_contain_text("teenindaja")
    expect(worker.locator(".shift")).to_contain_text("kokk")
    expect(worker.locator(".shift")).to_contain_text("Tiiger")
    expect(worker.locator(".shift")).to_contain_text("Enne: "+first["name"])
    assert worker.locator("main").evaluate("(e)=>e.scrollWidth<=e.clientWidth")
    worker.screenshot(path="/tmp/AXAR-PEOPLE-worker-phone.png")
    # Stale phone must not acknowledge a newer revision even when open in old tab.
    office.locator("#people-work tr",has_text="kokk").get_by_role("button",name="Muuda").click()
    office.fill("#people-work-start",day+"T10:30")
    office.fill("#people-work-end",day+"T12:30")
    office.fill("#people-work-reason","Uus kellaaeg")
    office.click("#people-work-save")
    expect(office.locator("#people-work")).to_contain_text("10:30")
    worker.get_by_role("button",name="Sain vahetusest aru").click()
    expect(worker.get_by_role("alert")).to_contain_text("Graafikut muudeti")
    worker.get_by_role("button",name="Värskenda").click()
    expect(worker.locator(".shift")).to_contain_text("10:30–12:30")
    worker.get_by_role("button",name="Sain vahetusest aru").click()
    expect(worker.locator(".shift .pill")).to_have_text("Kinnitatud")
    worker.click("#view-attendance");expect(worker.get_by_text("Registreeritud tasustatud aeg")).to_be_visible()
    worker.click("#logout");expect(worker.locator("#login")).to_be_visible()
    expect(worker.locator(".shift")).to_have_count(0)
    assert not errors,errors
    owner_ctx.close();worker_ctx.close()
