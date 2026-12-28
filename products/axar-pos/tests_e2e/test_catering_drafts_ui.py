"""Saved menu revisions through actual Office, synthetic data only."""
import httpx
from playwright.sync_api import expect
from conftest import HEADERS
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
    page.fill("#catering-title","Õhtu metsas")
    page.select_option("#catering-warehouse",str(wh))
    page.fill("#catering-guests","80")
    page.fill("#catering-search","Kohv")
    page.locator("#catering-matches button").first.click()
    page.click("#catering-zero-costs")
    page.click("#catering-calculate")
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
    page.select_option("#catering-draft-select",ident)
    page.click("#catering-draft-open")
    expect(page.locator("#catering-title")).to_have_value("Õhtu metsas")
    expect(page.locator("#catering-result")).to_contain_text("ajalooline hinnang v1")
    expect(page.locator("#catering-result")).to_contain_text("Laoseisu ja omahinna arvutamise hetk:")
    expect(page.locator("#catering-result")).to_contain_text("arvutamise hetkel fikseeritud laoseisu")
    page.fill("#catering-guests","96")
    page.click("#catering-calculate")
    expect(page.locator("#catering-result")).to_contain_text("96 portsjonit")
    page.click("#catering-draft-save")
    expect(page.locator("#catering-result")).to_contain_text("v2 salvestatud")
    with httpx.Client(base_url=page.srv.base,headers=MGR) as c:
        history=c.get(P+f"/catering/drafts/{ident}/history").json()
        assert [(d["revision"],d["guests"]) for d in history]==[(2,96),(1,80)]
