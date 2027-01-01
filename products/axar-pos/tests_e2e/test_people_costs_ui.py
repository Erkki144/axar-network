"""Actual owner/demo office workflow, synthetic data only."""
from datetime import date, timedelta

import re

import httpx
from playwright.sync_api import expect
from conftest import HEADERS
from people_views import add_time, form, go, on_day
from test_inventory_ui import page  # noqa:F401

MGR={**HEADERS,"X-Role":"manager"}
P="/api/v1/admin/people"


def test_people_work_two_places_rates_and_cost_result(page):
    errors=[]
    page.on("pageerror", lambda e: errors.append(str(e)))
    base=page.srv.base
    with httpx.Client(base_url=base,headers=MGR) as c:
        locs=c.get("/api/v1/admin/locations").json()["locations"]
        x=locs[0]["id"]
        y=c.post("/api/v1/admin/locations",json={"code":"PEOPLE-TEST-T","name":"Tiiger"});assert y.status_code==201,y.text
        y=y.json()["id"]
        staff=c.post("/api/v1/admin/staff",json={"display_name":"Näidistöötaja","roles":[{"role":"cashier","location_id":x}]})
        assert staff.status_code==201,staff.text
        sid=staff.json()["id"]
    page.goto(base+"/office/")
    page.click("#office-tab-people-costs")
    go(page,"result")
    expect(page.locator("#people-result")).to_be_visible()
    # The recorded shifts must already have ended even when CI runs before noon.
    day=(date.fromisoformat(page.locator("#people-date").input_value())-timedelta(days=1)).isoformat()
    on_day(page,day)
    go(page,"pay");form(page,"terms");form(page,"term")
    expect(page.locator("#people-term-effective")).to_have_value(day+"T00:00")
    # Base agreement 8€/h, Tiiger cook 10€/h. All through actual forms.
    page.select_option("#people-term-staff",sid)
    page.fill("#people-term-gross","8")
    page.fill("#people-term-burden","125")
    page.click("#people-term-save")
    expect(page.locator("#people-terms")).to_contain_text("8,00 €")
    page.select_option("#people-term-staff",sid)
    page.select_option("#people-term-place",str(y))
    page.fill("#people-term-job","kokk")
    page.click("#people-term-job-create")
    expect(page.locator("#people-term-job-create")).to_be_hidden()
    page.fill("#people-term-gross","10")
    page.fill("#people-term-burden","125")
    page.click("#people-term-save")
    expect(page.locator("#people-terms")).to_contain_text("10,00 €")
    go(page,"work")
    def record(place,job,start,end):
        add_time(page,staff=sid,place=place,job=job,day=day,start=start,end=end)
    record(x,"teenindaja","08:00","10:00")
    expect(page.locator("#people-work")).to_contain_text("teenindaja")
    record(y,"kokk","10:00","12:00")
    expect(page.locator("#people-work")).to_contain_text("kokk")
    go(page,"result")
    expect(page.locator("#people-result")).to_contain_text("20,00 €")
    expect(page.locator("#people-result")).to_contain_text("25,00 €")
    # A weekly plan is separately visible and not charged to actual pay.
    go(page,"week")
    page.locator("#people-week tbody tr",has_text="Näidistöötaja").get_by_role("button",name="+ vahetus",exact=True).first.click()
    page.select_option("#people-work-place",str(y))
    page.fill("#people-work-job","kokk")
    page.fill("#people-work-date",day)
    page.fill("#people-work-start","13:00")
    page.fill("#people-work-end","15:00")
    page.click("#people-work-save")
    expect(page.locator("#people-week").get_by_role("button", name=re.compile("Tiiger · kokk")).first).to_be_visible()
    # Recurring calendar-day cost is an estimate; actual daily cost can replace it.
    go(page,"cost");form(page,"rec")
    page.select_option("#people-rec-place",str(y))
    page.select_option("#people-rec-cat","rent")
    page.fill("#people-rec-amount","310")
    page.fill("#people-rec-note","Sünteetiline kuurent")
    page.click("#people-rec-save")
    expect(page.locator("#people-recurring")).to_contain_text("310,00 €")
    # Explicit cost inputs, not default zero.
    go(page,"result")
    expect(page.locator("#people-result")).to_contain_text("Puudub")
    go(page,"cost");form(page,"exp")
    page.select_option("#people-exp-place",str(y))
    page.select_option("#people-exp-cat","rent")
    page.fill("#people-exp-amount","5")
    page.select_option("#people-exp-status","confirmed")
    page.click("#people-exp-save")
    expect(page.locator("#people-expenses")).to_contain_text("5,00 €")
    page.select_option("#people-exp-place",str(y))
    page.select_option("#people-exp-cat","other")
    page.fill("#people-exp-amount","0")
    page.select_option("#people-exp-status","confirmed")
    page.click("#people-exp-save")
    expect(page.locator("#people-expenses tbody tr")).to_have_count(2)
    go(page,"result")
    expect(page.locator("#people-result tr",has_text="Tiiger")).to_contain_text("−30,00 €")
    page.reload()
    go(page,"result")
    on_day(page,day)
    expect(page.locator("#people-result tr",has_text="Tiiger")).to_contain_text("−30,00 €")
    page.locator("#people-result").scroll_into_view_if_needed()
    page.screenshot(path="/tmp/AXAR-PEOPLE-office.png")
    go(page,"week")
    page.screenshot(path="/tmp/AXAR-PEOPLE-week.png")
    page.set_viewport_size({"width":390,"height":844})
    expect(page.locator("#people-week")).to_be_visible()
    go(page,"result")
    expect(page.locator("#people-result")).to_be_visible()
    page.locator("#people-result").scroll_into_view_if_needed()
    page.screenshot(path="/tmp/AXAR-PEOPLE-mobile.png")
    assert not errors,errors


def test_people_planner_one_click_prefill_and_mobile_result_no_clipping(page):
    errors=[]
    page.on("pageerror", lambda e: errors.append(str(e)))
    base=page.srv.base
    with httpx.Client(base_url=base,headers=MGR) as c:
        loc=c.get("/api/v1/admin/locations").json()["locations"][0]["id"]
        person=c.post("/api/v1/admin/staff",json={"display_name":"Graafiku näidis","roles":[{"role":"cashier","location_id":loc}]})
        assert person.status_code==201
        sid=person.json()["id"]
    page.goto(base+"/office/")
    page.click("#office-tab-people-costs")
    go(page,"pay");form(page,"terms");form(page,"term")
    day=page.locator("#people-date").input_value()
    # Real UI records the known agreement. It is then offered as a suggestion,
    # never as a posted attendance record.
    page.select_option("#people-term-staff",sid)
    page.fill("#people-term-gross","8")
    page.fill("#people-term-burden","125")
    page.click("#people-term-save")
    expect(page.locator("#people-terms")).to_contain_text("8,00 €")
    page.select_option("#people-term-staff",sid)
    page.select_option("#people-term-place",str(loc))
    page.fill("#people-term-job","teenindaja")
    page.click("#people-term-job-create")
    expect(page.locator("#people-term-job-create")).to_be_hidden()
    page.fill("#people-term-gross","8")
    page.fill("#people-term-burden","125")
    page.click("#people-term-save")
    expect(page.locator("#people-terms")).to_contain_text("teenindaja")
    # Two clicks from the weekly grid for a default one-shift plan: start and confirm.
    go(page,"week")
    row=page.locator("#people-week tbody tr",has_text="Graafiku näidis")
    # Pick a date in the selected week no earlier than the agreement.
    row.get_by_role("button",name="+ vahetus",exact=True).last.click()
    expect(page.locator("#people-work-staff")).to_have_value(sid)
    expect(page.locator("#people-work-place")).to_have_value(str(loc))
    expect(page.locator("#people-work-job")).to_have_value("teenindaja")
    expect(page.locator("#people-edit-title")).to_have_text("Uus vahetus")      # a plan, never a worked time
    page.click("#people-work-save")
    expect(page.locator("#people-week")).to_contain_text("teenindaja")
    expect(page.locator("#people-section-week + .people-saved")).to_have_text("Salvestatud.")
    page.locator("#people-week tbody tr",has_text="Graafiku näidis").get_by_role("button",name="+ vahetus",exact=True).last.click()
    page.click("#people-work-save")
    expect(page.get_by_role("alert",name="")).to_contain_text("samal ajal juba teine vahetus")
    expect(page.locator("#people-work-job")).to_have_value("teenindaja")
    page.click("#people-work-cancel")
    if page.locator("#people-work-drop").count():page.click("#people-work-drop")
    assert page.locator("#people-week tbody tr",has_text="Graafiku näidis").get_by_role("button",name="teenindaja",exact=False).count()==1
    page.locator("#people-week tbody tr",has_text="Graafiku näidis").get_by_role("button",name="teenindaja",exact=False).click()
    expect(page.locator("#people-edit-title")).to_contain_text("Muudad vahetust")
    page.click("#people-work-cancel")
    expect(page.locator("#people-panel")).to_have_count(0)
    page.locator("#people-week tbody tr",has_text="Graafiku näidis").get_by_role("button",name="+ vahetus",exact=True).last.click()
    expect(page.locator("#people-work-staff")).to_be_enabled()
    expect(page.locator("#people-edit-title")).to_have_text("Uus vahetus")
    page.click("#people-work-cancel")
    page.click("#people-week-next")
    expect(page.locator("#people-week")).not_to_contain_text("teenindaja")
    go(page,"work")
    expect(page.locator("#people-date")).to_have_value(day)                      # another week on screen, the same business day
    go(page,"week")
    page.click("#people-week-prev")
    expect(page.locator("#people-week")).to_contain_text("teenindaja")
    page.set_viewport_size({"width":390,"height":844})
    go(page,"result")
    expect(page.locator("#people-result")).to_be_visible()
    # Every money cell, including result/status, is in the viewport without
    # horizontal scroll (the seven-day planning grid is deliberately scrollable).
    assert page.locator("#people-result tbody td").evaluate_all(
        "(cells) => cells.every(c => {const r=c.getBoundingClientRect();return r.left>=0 && r.right<=innerWidth})")
    page.screenshot(path="/tmp/AXAR-PEOPLE-mobile-cards.png")
    assert not errors,errors


def test_people_roster_ten_outlets_twenty_workers_filter_preserves_conflicts(page):
    """Practical roster scale, real browser and local API, synthetic names."""
    import time
    import uuid
    from datetime import date, datetime, timedelta, timezone
    base=page.srv.base
    key=lambda: str(uuid.uuid4())
    with httpx.Client(base_url=base,headers=MGR) as c:
        first=c.get("/api/v1/admin/locations").json()["locations"][0]["id"]
        locations=[first]
        for i in range(1,10):
            r=c.post("/api/v1/admin/locations",json={"code":f"PEOP-{i}","name":f"Testkoht {i:02}"})
            assert r.status_code==201,r.text
            locations.append(r.json()["id"])
        today=date.fromisoformat(c.get("/api/v1/admin/today").json()["business_date"])
        monday=today-timedelta(days=today.weekday())
        target=None
        for n in range(20):
            loc=locations[n%10]
            r=c.post("/api/v1/admin/staff",json={"display_name":f"Graafiku töötaja {n:02}","roles":[{"role":"cashier","location_id":loc}]})
            assert r.status_code==201,r.text
            sid=r.json()["id"]
            effective=datetime.combine(monday-timedelta(days=1),datetime.min.time(),timezone.utc).isoformat()
            for place,job in [(None,"*"),(loc,"teenindaja")]:
                r=c.post(P+"/terms",json={"staff_id":sid,"location_id":place,"position":job,"create_position":True,
                    "kind":"hourly","gross_cents":800,"employer_cost_bp":12500,
                    "effective_at":effective,"request_key":key()})
                assert r.status_code==201,r.text
            for d in range(5):
                start=datetime.combine(monday+timedelta(days=d),datetime.min.time(),timezone.utc)+timedelta(hours=7)
                r=c.post(P+"/work",json={"staff_id":sid,"location_id":loc,"position":"teenindaja","create_position":True,
                    "kind":"plan","status":"draft","starts_at":start.isoformat(),
                    "ends_at":(start+timedelta(hours=8)).isoformat(),"request_key":key()})
                assert r.status_code==201,r.text
            if n==0:
                target=sid
                anchor=datetime.combine(monday,datetime.min.time(),timezone.utc)
                r=c.post(P+"/work",json={"staff_id":sid,"location_id":loc,"position":"teenindaja","create_position":True,
                    "kind":"plan","status":"draft","starts_at":(anchor-timedelta(hours=3)).isoformat(),
                    "ends_at":(anchor+timedelta(hours=1)).isoformat(),"request_key":key()})
                assert r.status_code==201,r.text
    page.goto(base+"/office/")
    start=time.perf_counter()
    page.click("#office-tab-people-costs")
    expect(page.locator("#people-week tbody tr")).to_have_count(20,timeout=30000)
    load=time.perf_counter()-start
    page.click("#people-nav-week")
    start=time.perf_counter()
    page.fill("#people-week-search","Graafiku töötaja 00")
    expect(page.locator("#people-week tbody tr")).to_have_count(1)
    filtered=time.perf_counter()-start
    page.select_option("#people-week-place",str(locations[1]))
    expect(page.locator("#people-week")).to_contain_text("Teises kohas")
    expect(page.locator("#people-week tbody tr").get_by_role("button",name="Teises kohas:",exact=False)).to_have_count(6)
    expect(page.locator("#people-week")).to_contain_text("(jätkub)")
    page.locator("#people-week tbody tr").get_by_role("button",name="+ vahetus",exact=True).last.click()
    expect(page.locator("#people-work-staff")).to_have_value(target)
    expect(page.locator("#people-work-place")).to_have_value(str(locations[1]))
    # Wrong outlet's old wage/job does not silently become the new assignment.
    expect(page.locator("#people-work-job")).to_have_value("")
    page.fill("#people-work-job","kokk")
    page.click("#people-work-job-create")
    expect(page.locator("#people-work-job-create")).to_be_hidden()
    start=time.perf_counter()
    page.click("#people-work-save")
    expect(page.locator("#people-week").get_by_role("button", name=re.compile("Testkoht 01 · kokk")).first).to_be_visible()
    saved=time.perf_counter()-start
    expect(page.locator("#people-week tbody tr")).to_have_count(1)
    expect(page.locator("#people-week")).to_contain_text("Teises kohas")
    page.screenshot(path="/tmp/AXAR-PEOPLE-roster-scale.png")
    print(f"PEOPLE_UX_20x10 initial={load:.3f}s worker_filter={filtered:.3f}s save_and_refresh={saved:.3f}s")


def test_shared_rent_real_office_two_places_estimate_invoice_and_no_filter_reallocation(page):
    base=page.srv.base
    with httpx.Client(base_url=base,headers=MGR) as c:
        x=c.get("/api/v1/admin/locations").json()["locations"][0]["id"]
        y=c.post("/api/v1/admin/locations",json={"code":"SHARED-2","name":"Tiiger"})
        assert y.status_code==201
        y=y.json()["id"]
        person=c.post("/api/v1/admin/staff",json={"display_name":"Näidistöötaja","roles":[{"role":"cashier","location_id":x}]})
        assert person.status_code==201
    page.goto(base+"/office/");page.click("#office-tab-people-costs")
    # Actual Office form: payment due and expense are different.
    go(page,"shared");form(page,"shared")
    page.fill("#people-shared-key","synth-rent")
    page.fill("#people-shared-name","Jagatud rendi näidis")
    page.fill("#people-shared-accrual","310")
    page.fill("#people-shared-payment","930")
    page.fill(f"#people-shared-weight-{x}","50")
    page.fill(f"#people-shared-weight-{y}","30")
    expect(page.get_by_text("Jaotamata: 20%")).to_be_visible()
    page.click("#people-shared-save")
    expect(page.locator("#people-shared-costs")).to_contain_text("930,00 €")
    expect(page.locator("#people-shared-costs")).to_contain_text("Jaotamata: 62,00 €")
    # Replace the same cost pool, not add another rent.
    page.select_option("#people-shared-existing","synth-rent")
    page.select_option("#people-shared-status","confirmed")
    page.fill("#people-shared-accrual","620")
    page.fill("#people-shared-payment","0")
    page.fill("#people-shared-source","SYNTH-INVOICE-01:1")
    page.click("#people-shared-save")
    expect(page.locator("#people-shared-costs")).to_contain_text("Jaotamata: 124,00 €")
    expect(page.locator("#people-shared-costs tbody tr")).to_have_count(1)
    page.reload();go(page,"shared")
    expect(page.locator("#people-shared-costs")).to_contain_text("620,00 €")
    go(page,"result")
    expect(page.locator("#people-shared-day")).to_be_visible()
    go(page,"shared");form(page,"shared")
    page.select_option("#people-shared-existing","synth-rent")
    page.screenshot(path="/tmp/AXAR-shared-rent-office.png")
    assert page.locator("#people-shared-costs tbody tr").count()==1


def test_closed_site_can_record_cost_and_zero_work_without_any_staff(page):
    base=page.srv.base
    with httpx.Client(base_url=base,headers=MGR) as c:
        loc=c.get("/api/v1/admin/locations").json()["locations"][0]["id"]
        assert c.get("/api/v1/admin/staff").json()==[]
    page.goto(base+"/office/");page.click("#office-tab-people-costs")
    expect(page.get_by_text("Töötajaid pole registris.",exact=False)).to_be_visible()
    go(page,"cost");form(page,"exp")
    page.select_option("#people-exp-place",str(loc))
    page.select_option("#people-exp-cat","rent")
    page.fill("#people-exp-amount","10")
    page.select_option("#people-exp-status","confirmed")
    page.click("#people-exp-save");expect(page.locator("#people-expenses")).to_contain_text("10,00 €")
    page.select_option("#people-exp-place",str(loc))
    page.select_option("#people-exp-cat","other")
    page.fill("#people-exp-amount","0")
    page.select_option("#people-exp-status","confirmed")
    page.click("#people-exp-save")
    expect(page.locator("#people-expenses tbody tr")).to_have_count(2)
    go(page,"close")
    expect(page.locator("#people-result")).to_contain_text("Puudub")
    page.fill(f"#people-zero-reason-{loc}","Kiosk oli suletud")
    page.check(f"#people-zero-confirm-{loc}")
    page.click(f"#people-zero-save-{loc}")
    expect(page.get_by_text("Tööaeg 0 h – eraldi kinnitatud: Kiosk oli suletud")).to_be_visible()
    expect(page.locator("#people-result")).to_contain_text("−10,00 €")
    page.reload();go(page,"result")
    expect(page.locator("#people-result")).to_contain_text("−10,00 €")
    page.click("#people-nav-close")
    page.fill(f"#people-zero-reason-{loc}","Kontrollimata tööaeg")
    page.click(f"#people-zero-save-{loc}")
    expect(page.locator("#people-result")).to_contain_text("Puudub")


def test_people_settings_names_and_defaults_are_editable_and_touch_targets_work(page):
    base=page.srv.base
    with httpx.Client(base_url=base,headers=MGR) as c:
        loc=c.get("/api/v1/admin/locations").json()["locations"][0]["id"]
        person=c.post("/api/v1/admin/staff",json={"display_name":"Näidistöötaja","roles":[{"role":"cashier","location_id":loc}]})
        assert person.status_code==201
    page.goto(base+"/office/");page.click("#office-tab-people-costs")
    page.click("#people-nav-settings")
    page.fill("#people-position-name","Kokk")
    page.click("#people-position-create")
    expect(page.locator("#people-positions")).to_contain_text("Kokk")
    page.locator("#people-positions tr",has_text="Kokk").get_by_role("button",name="Muuda").click()
    page.fill("#people-position-edit-name","Peakokk");page.click("#people-position-save")
    expect(page.locator("#people-positions")).to_contain_text("Peakokk")
    page.fill("#people-default-start","12:99");page.fill("#people-default-duration","6.5");page.click("#people-default-save")
    expect(page.get_by_role("alert",name="")).to_contain_text("Kontrolli algusaega")
    page.fill("#people-default-start","08:30")
    page.click("#people-default-save")
    expect(page.get_by_text("Praegu: 08:30",exact=False)).to_be_visible()
    expect(page.locator("#people-default-start")).to_have_value("08:30")
    # Real target sizes, text contrast and keyboard focus design checks.
    for id in ("people-position-create","people-default-save","people-nav-settings"):
        locat=page.locator("#"+id)
        expect(locat).to_be_visible()
        size=locat.evaluate("(e)=>{const r=e.getBoundingClientRect();return [r.height,r.width,getComputedStyle(e).minHeight]}")
        assert size[0]>=40 and size[1]>=40,(id,size)                    # a mouse on a computer: as in the whole office
    assert page.locator("#people-default-save").evaluate("""e=>{
      const c=getComputedStyle(e);const rgb=x=>x.match(/\\d+/g).slice(0,3).map(Number);
      const lum=x=>rgb(x).map(v=>{v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4})
        .reduce((a,v,i)=>a+v*[.2126,.7152,.0722][i],0);const a=lum(c.color),b=lum(c.backgroundColor);
      return (Math.max(a,b)+.05)/(Math.min(a,b)+.05)>=4.5;
    }""")
    go(page,"week")
    page.locator("#people-week tbody tr").get_by_role("button",name="+ vahetus",exact=True).last.click()
    expect(page.locator("#people-work-start")).to_have_value("08:30")
    expect(page.locator("#people-work-end")).to_have_value("15:00")
    page.select_option("#people-work-place",str(loc));page.fill("#people-work-job","Peakokk")
    page.click("#people-work-save")
    expect(page.locator("#people-week")).to_contain_text("Peakokk")
    expect(page.locator("#people-week")).to_contain_text("08:30–15:00")
    page.click("#people-nav-settings")
    page.fill("#people-default-start","10:00");page.fill("#people-default-duration","8")
    page.click("#people-default-save")
    expect(page.get_by_text("Praegu: 10:00",exact=False)).to_be_visible()
    go(page,"week")
    expect(page.locator("#people-week")).to_contain_text("08:30–15:00")
    page.reload();go(page,"settings")
    expect(page.locator("#people-default-start")).to_have_value("10:00")
    go(page,"week")
    expect(page.locator("#people-week")).to_contain_text("08:30–15:00")
    go(page,"settings");page.screenshot(path="/tmp/AXAR-PEOPLE-settings-office.png")
    page.set_viewport_size({"width":390,"height":844})
    assert page.locator("#people-default-save").evaluate("(e)=>{const r=e.getBoundingClientRect();return r.left>=0 && r.right<=innerWidth}")


def test_unknown_job_requires_explicit_registry_action_and_preserves_input(page):
    base=page.srv.base
    with httpx.Client(base_url=base,headers=MGR) as c:
        loc=c.get("/api/v1/admin/locations").json()["locations"][0]["id"]
        s=c.post("/api/v1/admin/staff",json={"display_name":"Näidistöötaja","roles":[{"role":"cashier","location_id":loc}]})
        assert s.status_code==201
    page.goto(base+"/office/");page.click("#office-tab-people-costs")
    page.locator("#people-week tbody tr").get_by_role("button",name="+ vahetus",exact=True).first.click()
    page.select_option("#people-work-place",str(loc))
    page.fill("#people-work-job","Teenidaja")
    page.click("#people-work-save")
    expect(page.get_by_role("alert",name="")).to_contain_text("Amet puudub registrist")
    expect(page.locator("#people-work-job")).to_have_value("Teenidaja")
    with httpx.Client(base_url=base,headers=MGR) as c:
        assert c.get(P+"/positions").json()==[]
    page.fill("#people-work-job","Teenindaja");page.click("#people-work-job-create")
    expect(page.locator("#people-work-job-create")).to_be_hidden()
    page.click("#people-work-save")
    expect(page.locator("#people-week")).to_contain_text("Teenindaja")
    go(page,"settings")
    expect(page.locator("#people-positions")).to_contain_text("Teenindaja")

def test_pending_expense_save_preserves_next_workflow_controls(page):
    base=page.srv.base
    with httpx.Client(base_url=base,headers=MGR) as c:
        loc=c.get("/api/v1/admin/locations").json()["locations"][0]["id"]
    page.goto(base+"/office/");page.click("#office-tab-people-costs")
    go(page,"cost");form(page,"exp");form(page,"shared")
    page.select_option("#people-exp-place",str(loc))
    page.fill("#people-exp-amount","10")
    page.select_option("#people-exp-status","confirmed")
    held=[]
    def intercept(route):
        if route.request.method=="POST":held.append(route)
        else:route.continue_()
    page.route("**/api/v1/admin/people/day-costs",intercept)
    try:
        with page.expect_request(lambda r:r.method=="POST" and r.url.endswith("/day-costs")):
            page.click("#people-exp-save")
        # The old UI allowed navigating/filling the next form while its entire DOM
        # was about to be replaced by the pending write's refresh.
        expect(page.locator("#people-nav-result")).to_be_disabled(timeout=1000)
        expect(page.locator("#people-shared-name")).to_be_disabled()
    finally:
        for route in held:route.continue_()
        page.unroute("**/api/v1/admin/people/day-costs",intercept)
    expect(page.locator("#people-expenses")).to_contain_text("10,00 €")
    expect(page.locator("#people-nav-result")).to_be_enabled()
    expect(page.locator("#people-shared-name")).to_be_enabled()
    go(page,"close")
    page.fill(f"#people-zero-reason-{loc}","Kiosk oli suletud")
    page.check(f"#people-zero-confirm-{loc}")
    page.click(f"#people-zero-save-{loc}")
    expect(page.get_by_text("Tööaeg 0 h – eraldi kinnitatud: Kiosk oli suletud")).to_be_visible()

def test_failed_expense_save_keeps_input_and_restores_only_enabled_controls(page):
    base=page.srv.base
    page.goto(base+"/office/");page.click("#office-tab-people-costs")
    go(page,"cost");form(page,"exp");form(page,"shared")
    expect(page.locator("#people-shared-source")).to_be_disabled()               # an estimate has no invoice line
    page.fill("#people-exp-amount","12,34")
    page.select_option("#people-exp-status","confirmed")
    held=[]
    def intercept(route):
        if route.request.method=="POST":held.append(route)
        else:route.continue_()
    page.route("**/api/v1/admin/people/day-costs",intercept)
    with page.expect_request(lambda r:r.method=="POST" and r.url.endswith("/day-costs")):
        page.click("#people-exp-save")
    expect(page.locator("#people-nav-result")).to_be_disabled()
    assert len(held)==1
    held[0].fulfill(status=503,content_type="application/json",body='{"detail":"Synthetic temporary error"}')
    page.unroute("**/api/v1/admin/people/day-costs",intercept)
    expect(page.locator("#people-exp-save")).to_be_enabled()
    expect(page.locator("#people-exp-amount")).to_have_value("12,34")
    expect(page.locator("#people-nav-result")).to_be_enabled()
    expect(page.locator("#people-shared-source")).to_be_disabled()
    expect(page.locator("#people-expenses")).not_to_contain_text("12,34 €")
    page.click("#people-exp-save")
    expect(page.locator("#people-expenses")).to_contain_text("12,34 €")
