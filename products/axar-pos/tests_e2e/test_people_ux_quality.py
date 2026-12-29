"""Measured actual PEOPLE responsive UX, not a visual mockup."""
import uuid
import httpx
from playwright.sync_api import expect
from conftest import HEADERS
from people_views import HOME, go
from test_inventory_ui import page  # noqa:F401

P="/api/v1/admin/people"
MGR={**HEADERS,"X-Role":"manager"}


def test_people_all_mobile_tables_and_controls_are_visible_and_reachable(page):
    base=page.srv.base
    with httpx.Client(base_url=base,headers=MGR) as c:
        loc=c.get("/api/v1/admin/locations").json()["locations"][0]["id"]
        s=c.post("/api/v1/admin/staff",json={"display_name":"Näidistöötaja pika ametinimega","roles":[{"role":"cashier","location_id":loc}]})
        assert s.status_code==201,s.text
        sid=s.json()["id"]
        day=c.get("/api/v1/admin/today").json()["business_date"]
        def post(path,row):
            r=c.post(P+path,json=row);assert r.status_code==201,r.text;return r.json()
        job=post("/positions",{"name":"Külastajate toitlustuse ja teeninduse vanem","request_key":"ux-job-long01"})
        post("/terms",{"staff_id":sid,"position":"*","location_id":None,"kind":"hourly","gross_cents":850,
            "employer_cost_bp":12500,"effective_at":day+"T00:00:00+02:00","request_key":"ux-term-base1"})
        post("/terms",{"staff_id":sid,"position":job["name"],"position_id":job["id"],"location_id":loc,"kind":"hourly","gross_cents":1000,
            "employer_cost_bp":12500,"effective_at":day+"T00:00:00+02:00","request_key":"ux-term-place1"})
        post("/work",{"staff_id":sid,"location_id":loc,"position":job["name"],"position_id":job["id"],
            "kind":"plan","status":"draft","starts_at":day+"T09:00:00+02:00","ends_at":day+"T17:00:00+02:00","request_key":str(uuid.uuid4())})
        post("/recurring-costs",{"location_id":loc,"category":"rent","effective_from":day[:7]+"-01","monthly_cents":31000,
            "note":"Väga pikk sünteetiline lepingu kirjeldus ja kontrollimise põhjendus","request_key":"ux-month-cost1"})
        post("/day-costs",{"location_id":loc,"category":"other","business_date":day,"amount_cents":12345,
            "status":"confirmed","note":"Pikk märkus tegeliku päeva kuludokumentide kohta","request_key":"ux-day-cost01"})
        post("/shared-costs",{"pool_key":"long-shared-pool","name":"Pika nimetusega ühine kulukogum","period_start":day[:7]+"-01",
            "category":"rent","accrual_cents":31000,"payment_due_cents":93000,"status":"estimated","request_key":"ux-shared-key1",
            "weights":[{"location_id":loc,"weight_bp":8000}]})
    page.goto(base+"/office/");page.click("#office-tab-people-costs")
    go(page,"settings")
    expect(page.locator("#people-positions")).to_contain_text("Külastajate toitlustuse")
    observations=[]
    for width in (390,768,1280):
        page.set_viewport_size({"width":width,"height":844})
        for view in ("week","work","pay","result","cost","settings"):
            go(page,view)
            if view=="week":page.locator("#people-week button",has_text="+ vahetus").locator("visible=true").first.click()   # the shift form too
            closed=page.locator(".people-more:not([open]) > summary")
            while closed.count():closed.first.click()
            boxes=page.locator(".people-report-scroll").evaluate_all("""xs=>xs.filter(x=>x.querySelector('table')?.id!=='people-week').map(x=>{
              const t=x.querySelector('table');return {id:t.id,overflow:x.scrollWidth-x.clientWidth};
            })""")
            controls=page.locator(".people-views button,.people-bar button,.people-form-grid button,.people-table button,#people-week button,#people-refresh,#people-week-prev,#people-week-next,#people-date,#people-week-search,#people-week-place,.people-form-grid input:not([type=checkbox]),.people-form-grid select").evaluate_all("""xs=>xs.filter(x=>x.getClientRects().length>0).map(x=>{
              const r=x.getBoundingClientRect();return {text:x.textContent, id:x.id, h:r.height,w:r.width};
            })""")
            least=40 if width>980 else 48                                   # a mouse on a computer: as in the whole office
            too_small=[x for x in controls if min(x["h"],x["w"])<(24 if x["text"]=="+ vahetus" and width>980 else least)]
            overflowing=[x for x in boxes if x["overflow"]>2]
            global_overflow=page.evaluate("document.documentElement.scrollWidth-innerWidth")
            contrast_fail=page.locator(".people-views button,.people-bar button,.people-form-grid button,.people-table button,#people-week button,#people-refresh,#people-week-prev,#people-week-next").evaluate_all(r"""xs=>{
              const parse=s=>{const a=s.match(/[\d.]+/g)?.map(Number)||[];return a.length>=3?[a[0],a[1],a[2],a.length>3?a[3]:1]:[0,0,0,0];};
              const over=(a,b)=>a.slice(0,3).map((v,i)=>v*a[3]+b[i]*(1-a[3])).concat(1);
              const lum=a=>a.slice(0,3).map(v=>{v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4}).reduce((a,v,i)=>a+v*[.2126,.7152,.0722][i],0);
              return xs.filter(e=>!e.disabled&&e.getClientRects().length).map(e=>{
                const chain=[];for(let n=e;n;n=n.parentElement)chain.push(parse(getComputedStyle(n).backgroundColor));
                let bg=[255,255,255,1];for(const c of chain.reverse())bg=over(c,bg);
                const fg=over(parse(getComputedStyle(e).color),bg),a=lum(bg),b=lum(fg);
                return {text:e.textContent,ratio:(Math.max(a,b)+.05)/(Math.min(a,b)+.05)};
              }).filter(x=>x.ratio<4.5);
            }""")
            observations.append({"width":width,"view":view,"tables":len(boxes),"controls":len(controls),"overflow":overflowing,"small":too_small,"global_overflow":global_overflow,"contrast_fail":contrast_fail})
            if view=="week":page.click("#people-work-cancel")
    print("PEOPLE_UX_QUALITY",observations)
    assert all(not x["overflow"] for x in observations),observations
    assert all(not x["small"] for x in observations),observations
    assert all(x["global_overflow"]<=2 for x in observations),observations
    assert all(not x["contrast_fail"] for x in observations),observations
    page.set_viewport_size({"width":390,"height":844})
    # Populated demo must actually navigate every section. Empty roster
    # disables worker-only links; SCOUT inventories those without clicking.
    for anchor in ("result","week","work","pay","portal","cost","shared","close","settings"):
        if anchor in ("portal","shared","close"):go(page,HOME[anchor])
        control=page.locator("#people-nav-"+anchor)
        expect(control).to_be_enabled()
        control.click()
        expect(page.locator("#people-section-"+anchor)).to_be_in_viewport()
    page.click("#people-nav-settings")
    expect(page.locator("[aria-busy=true]")).to_have_count(0)             # the view has loaded
    page.locator("#people-position-name").focus()
    page.keyboard.press("Tab")
    assert page.locator("#people-position-create").evaluate("e=>document.activeElement===e && getComputedStyle(e).outlineStyle!=='none'"),"keyboard focus"
    page.screenshot(path="/tmp/AXAR-PEOPLE-settings-mobile.png")
