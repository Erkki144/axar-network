"""Saved menu revisions through actual Office, synthetic data only."""
from datetime import date, timedelta
import httpx
from playwright.sync_api import expect
from conftest import HEADERS
from held import has_come
from test_inventory_ui import page  # noqa:F401

MGR={**HEADERS,"X-Role":"manager"}
P="/api/v1/inventory"


def test_catering_save_lost_response_reopen_and_revise(page):
    # The demo's existing coffee has no stock source; missing cost is still saved as draft evidence.
    with httpx.Client(base_url=page.srv.base,headers=MGR) as c:
        loc=c.get("/api/v1/admin/locations").json()["locations"][0]["id"]
        wh=c.post(P+"/warehouses",json={"location_id":loc,"code":"CATER-DRAFT","name":"Sündmuste ladu","is_default":False})
        assert wh.status_code==201,wh.text
        wh=wh.json()["id"]
    page.goto(page.srv.base+"/office/")
    page.click("#office-tab-catering")
    page.click("#catering-draft-new")
    page.fill("#catering-title","Õhtu metsas")
    page.select_option("#catering-warehouse",str(wh))
    page.fill("#catering-day",(date.today()+timedelta(days=7)).isoformat())
    page.fill("#catering-guests","80")
    page.fill("#catering-search","Kohv")
    page.locator("#catering-matches button").first.click()
    page.click("#catering-costs summary")
    page.click("#catering-zero-costs")
    expect(page.locator("#catering-result")).to_contain_text("80 portsjonit")
    expect(page.locator("#catering-draft-save")).to_be_enabled()
    saved=[]
    def lose(route):
        if route.request.method=="POST":
            response=route.fetch()
            assert response.status==201
            saved.append(route.request.post_data_json["request_key"])
            route.abort()
        else:route.continue_()
    page.route("**/api/v1/inventory/catering/drafts",lose)
    page.click("#catering-draft-save")
    expect(page.locator("#catering-draft-save")).to_have_text("Proovi salvestamist uuesti")
    page.unroute("**/api/v1/inventory/catering/drafts",lose)
    page.click("#catering-draft-save")
    expect(page.locator("#catering-result")).to_contain_text("v1 salvestatud")
    with httpx.Client(base_url=page.srv.base,headers=MGR) as c:
        rows=c.get(P+"/catering/drafts").json()
        assert len(rows)==1 and rows[0]["revision"]==1
        ident=rows[0]["draft_id"]
    page.reload()
    page.click("#office-tab-catering")
    page.click(f'[data-open="{ident}"]')
    expect(page.locator("#catering-title")).to_have_value("Õhtu metsas")
    expect(page.locator("#catering-result")).to_contain_text("Salvestatud arvestus v1")
    expect(page.locator("#catering-result")).to_contain_text("Laoseisu ja omahinna arvutamise hetk:")
    expect(page.locator("#catering-result")).to_contain_text("arvutamise hetkel fikseeritud laoseisu")
    page.fill("#catering-guests","96")
    expect(page.locator("#catering-result")).to_contain_text("96 portsjonit")
    page.click("#catering-draft-save")
    expect(page.locator("#catering-result")).to_contain_text("v2 salvestatud")
    with httpx.Client(base_url=page.srv.base,headers=MGR) as c:
        history=c.get(P+f"/catering/drafts/{ident}/history").json()
        assert [(d["revision"],d["guests"]) for d in history]==[(2,96),(1,80)]


def test_catering_history_keeps_current_editor_and_original_snapshots(page):
    with httpx.Client(base_url=page.srv.base,headers=MGR) as c:
        loc=c.get("/api/v1/admin/locations").json()["locations"][0]["id"]
        res=c.post(P+"/warehouses",json={"location_id":loc,"code":"HISTORY","name":"Ajaloo ladu","is_default":False})
        assert res.status_code==201,res.text
        wh=res.json()["id"]
    page.goto(page.srv.base+"/office/")
    page.click("#office-tab-catering")
    page.click("#catering-draft-new")
    page.fill("#catering-title","Algne metsapidu")
    page.select_option("#catering-warehouse",str(wh))
    page.fill("#catering-day",(date.today()+timedelta(days=7)).isoformat())
    page.fill("#catering-guests","80")
    page.fill("#catering-search","Kohv")
    page.locator("#catering-matches button").first.click()
    page.click("#catering-costs summary")
    page.click("#catering-zero-costs")
    page.click("#catering-draft-save")
    expect(page.locator("#catering-result")).to_contain_text("v1 salvestatud")
    page.fill("#catering-title","Muudetud metsapidu")
    page.fill("#catering-guests","96")
    page.click("#catering-draft-save")
    expect(page.locator("#catering-result")).to_contain_text("v2 salvestatud")
    with httpx.Client(base_url=page.srv.base,headers=MGR) as c:
        ident=c.get(P+"/catering/drafts").json()[0]["draft_id"]
        before=c.get(P+f"/catering/drafts/{ident}/history").json()
    page.fill("#catering-title","Uus mustand")
    page.fill("#catering-guests","105")
    expect(page.locator("#catering-result")).to_contain_text("105 portsjonit")
    writes=[]
    page.on("request",lambda req:writes.append(req.url) if req.method=="POST" and "/catering/" in req.url else None)
    page.click("#catering-history-open")
    expect(page.locator("#catering-history-close")).to_be_focused()
    expect(page.locator("#catering-history-list")).to_contain_text("Algne metsapidu")
    page.locator("#catering-history-list button[data-revision='1']").click()
    archived=page.locator("#catering-history-result")
    expect(archived).to_contain_text("Algne metsapidu")
    expect(archived).to_contain_text("80 portsjonit")
    expect(page.locator("#catering-history-list button[data-revision='1']")).to_have_attribute("aria-pressed","true")
    expect(archived).to_contain_text("Ainult vaatamiseks")
    page.locator("#catering-history-list button[data-revision='2']").click()
    expect(archived).to_contain_text("Muudetud metsapidu")
    expect(archived).to_contain_text("96 portsjonit")
    # The exact-number control can reach old revisions outside the first list page;
    # nonexistent revisions must not fall back to the latest result.
    page.fill("#catering-history-revision","99")
    page.click("#catering-history-load")
    expect(page.locator("#catering-history")).to_contain_text("Versiooni ei õnnestunud avada")
    expect(archived).to_be_empty()
    page.fill("#catering-history-revision","1")
    page.click("#catering-history-load")
    expect(archived).to_contain_text("80 portsjonit")
    # Normal delayed response from an earlier selection must not replace the
    # later selected revision or reappear after history has been closed.
    held=[]
    def delay(route):
        held.append((route,route.fetch()))
    pattern="**/catering/drafts/*?revision=1"
    page.route(pattern,delay)
    page.locator("#catering-history-list button[data-revision='1']").click()
    page.locator("#catering-history-list button[data-revision='2']").click()
    expect(archived).to_contain_text("96 portsjonit")
    has_come(page,held)
    route,response=held.pop()
    route.fulfill(response=response)
    expect(archived).to_contain_text("96 portsjonit")
    page.locator("#catering-history-list button[data-revision='1']").click()
    expect(page.locator("#catering-history")).to_contain_text("Laadin versiooni v1")
    page.click("#catering-history-close")
    has_come(page,held)
    route,response=held.pop()
    route.fulfill(response=response)
    page.unroute(pattern,delay)
    expect(archived).to_be_empty()
    expect(page.locator("#catering-history")).to_be_hidden()
    expect(page.locator("#catering-history-open")).to_be_focused()
    expect(page.locator("#catering-title")).to_have_value("Uus mustand")
    expect(page.locator("#catering-guests")).to_have_value("105")
    expect(page.locator("#catering-result")).to_contain_text("105 portsjonit")
    expect(page.locator("#catering-draft-save")).to_be_enabled()
    assert writes==[]
    page.click("#catering-draft-save")
    expect(page.locator("#catering-result")).to_contain_text("v3 salvestatud")
    with httpx.Client(base_url=page.srv.base,headers=MGR) as c:
        after=c.get(P+f"/catering/drafts/{ident}/history").json()
        assert [(d["revision"],d["guests"]) for d in after]==[(3,105),(2,96),(1,80)]
        assert after[1:]==before
