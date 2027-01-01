"""Actual Office menu estimate — no real contacts, payments or stock posting by preview."""
from datetime import datetime
from zoneinfo import ZoneInfo
import httpx
from playwright.sync_api import expect
from conftest import HEADERS
from held import has_come
from test_inventory_ui import page  # noqa:F401

MGR = {**HEADERS, "X-Role": "manager"}
P = "/api/v1/inventory"


def test_catering_menu_builder_recalculates_ingredients_and_margin(page):
    today = datetime.now(ZoneInfo("Europe/Tallinn")).date().isoformat()
    with httpx.Client(base_url=page.srv.base, headers=MGR) as c:
        loc = c.get("/api/v1/admin/locations").json()["locations"][0]["id"]
        wh = c.post(P+"/warehouses", json={"location_id":loc,"code":"CATER-1","name":"Catering ladu","is_default":False})
        assert wh.status_code==201, wh.text
        wh=wh.json()["id"]
        item=c.post(P+"/items",json={"sku":"CATER-ING","name":"Kartul C1","kind":"ingredient","uom":"kg"})
        assert item.status_code==201,item.text
        item=item.json()["id"]
        sup=c.post(P+"/suppliers",json={"code":"CATER-SUP","name":"Näidistarnija"})
        assert sup.status_code==201,sup.text
        sup=sup.json()["id"]
        doc=c.post(P+"/documents",json={"supplier_id":sup,"doc_type":"delivery_note","doc_no":"CATER-01",
          "doc_date":today,"warehouse_id":wh,"lines":[{"item_id":item,"qty_micro":10_000_000,"net_cents":5000,"vat_rate_bp":2400}]})
        assert doc.status_code==201,doc.text
        posted=c.post(P+f"/documents/{doc.json()['id']}/post")
        assert posted.status_code==200,posted.text
        prod=next(p for p in c.get(P+"/offers").json() if p["name"]=="Päevasupp")
        rec=c.post(P+"/recipes",json={"product_id":prod["id"],"valid_from":today,
                                       "lines":[{"item_id":item,"qty_micro":200000}]})
        assert rec.status_code==201,rec.text
        before=c.get(P+"/stock").json()

    page.goto(page.srv.base+"/office/")
    page.click("#office-tab-catering")
    page.click("#catering-draft-new")
    expect(page.locator("#catering-title")).to_be_focused()
    page.select_option("#catering-warehouse",str(wh))
    page.fill("#catering-day",today)
    page.fill("#catering-search","Päevasupp")
    page.locator(f'#catering-matches [data-product-id="{prod["id"]}"]').click()
    expect(page.locator("#catering-calc")).to_contain_text("Kirjuta külaliste arv")
    page.fill("#catering-guests","20")
    row=page.locator(f'.catering-line[data-product="{prod["id"]}"]')
    row.get_by_label("Hind KM-ga").fill("12,40")
    page.click("#catering-costs summary")
    page.click("#catering-zero-costs")
    page.fill("#catering-cost-labour","15")
    # Nobody presses "calculate": the figures follow what is typed.
    out=page.locator("#catering-result")
    expect(out).to_contain_text("Vaja 4 kg")
    expect(out).to_contain_text("200,00 €")
    expect(out).to_contain_text("165,00 €")
    expect(row.locator(".catering-sum")).to_have_text("248,00 €20 portsjonit")
    # An answer about 20 guests that comes after the one about 60 changes nothing.
    held=[]
    def slow(route):
        if route.request.post_data_json["guests"]==40: held.append((route,route.fetch()))
        else: route.continue_()
    page.route("**/catering/preview",slow)
    page.fill("#catering-guests","40")
    page.wait_for_function("()=>document.querySelector('#catering-calc').textContent==='Arvutan…'")
    has_come(page,held)
    page.fill("#catering-guests","60")
    expect(out).to_contain_text("Vaja 12 kg")
    assert len(held)==1
    held[0][0].fulfill(response=held[0][1])
    page.wait_for_timeout(200)
    page.unroute("**/catering/preview",slow)
    expect(out).to_contain_text("Vaja 12 kg")
    expect(out).to_contain_text("Puudu 2 kg")
    expect(out).to_contain_text("525,00 €")
    page.set_viewport_size({"width":390,"height":844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1")
    expect(page.locator("#catering-mini")).to_contain_text("12,40 € inimene · tulemus 525,00 €")
    with httpx.Client(base_url=page.srv.base,headers=MGR) as c:
        assert c.get(P+"/stock").json()==before

def test_catering_quantity_and_margin_display_remain_exact(page):
    page.goto(page.srv.base+"/office/")
    values=page.evaluate(r"""async () => {
      const {displayScaledInteger}=await import('/office/office-catering.mjs');
      return [[9007199254740991,6],[-9007199254740991,6],[9007199254740991,2],
        [999999999999999,6],[4000000,6],[8500,2],[null,2]].map(([v,d])=>
        displayScaledInteger(v,d).replace(/[\s\u00a0\u202f]/g,''));
    }""")
    assert values==["9007199254,740991","−9007199254,740991","90071992547409,91",
                    "999999999,999999","4","85","—"]
