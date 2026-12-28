"""Opening stock through the real Office UI, including durable review after reload."""
import httpx
from playwright.sync_api import expect
from test_inventory_ui import open_inventory, page  # noqa:F401
from conftest import HEADERS

MGR={**HEADERS,'X-Role':'manager'}


def test_opening_stock_survives_reload_and_values_goods(page):
    with httpx.Client(base_url=page.srv.base,headers=MGR) as c:
        w=c.get('/api/v1/inventory/warehouses').json()[0]
        i=c.post('/api/v1/inventory/items',json={'sku':'OPEN-UI','name':'Algsaldo Cola','kind':'resale','uom':'pcs'})
        assert i.status_code==201,i.text
        item=i.json()['id']
    open_inventory(page);page.click('[data-tab="counts"]');page.click('#opening-stock-button')
    page.set_viewport_size({'width':390,'height':844})
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert page.evaluate("Array.from(document.querySelectorAll('#opening-form input:not([type=checkbox]), #opening-form select')).every(e=>parseFloat(getComputedStyle(e).fontSize)>=16 && e.getBoundingClientRect().height>=44)")
    page.select_option('#opening-wh',str(w['id']))
    page.fill('#opening-source','Kontrollitud sünteetiline algsaldo')
    row=page.locator('.opening-row').first
    row.locator('select').select_option(str(item));row.locator('input').nth(0).fill('48');row.locator('input').nth(1).fill('38,40')
    page.click('#opening-prepare');expect(page.locator('#opening-review')).to_contain_text('38,40 €')
    with httpx.Client(base_url=page.srv.base,headers=MGR) as c:
        assert not any(x['item_id']==item for x in c.get('/api/v1/inventory/stock').json())
    page.reload();open_inventory(page);page.click('[data-tab="counts"]');page.click('#opening-stock-button')
    expect(page.locator('#opening-history')).to_contain_text('Mustand')
    page.locator('#opening-history').get_by_text('Ava',exact=True).click()
    page.set_viewport_size({'width':390,'height':844});expect(page.locator('#opening-post')).to_be_disabled()
    page.check('#opening-cutover-confirm');expect(page.locator('#opening-post')).to_be_enabled();page.click('#opening-post')
    expect(page.locator('#opening-stock')).to_contain_text('Algseis on kinnitatud')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    with httpx.Client(base_url=page.srv.base,headers=MGR) as c:
        balances=[x for x in c.get('/api/v1/inventory/stock').json() if x['item_id']==item]
        assert len(balances)==1 and (balances[0]['qty_micro'],balances[0]['value_cents'])==(48000000,3840)
        assert c.get('/api/v1/inventory/reconciliation').json()['ok']
