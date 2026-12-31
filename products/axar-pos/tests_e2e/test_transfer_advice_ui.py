import time
import pytest
import httpx
from playwright.sync_api import expect
from test_server_auth import auth_server, OWNER_PW
from test_ai_intelligence_ui import _seed_stock
from axar_pos import auth


@pytest.mark.parametrize("committed",[True,False],ids=["response-lost-after-commit","not-yet-committed"])
def test_ordered_transfer_mobile_confirm_and_history(browser,auth_server,committed):
    srv=auth_server;_seed_stock(srv)
    for code,name in [('ILLU','Illu'),('TIIGER','Tiiger')]:
        r=httpx.post(srv.base+'/api/v1/admin/locations',headers=srv.owner_headers,json={'code':code,'name':name})
        assert r.status_code==201,r.text
    ctx=browser.new_context(viewport={'width':390,'height':844})
    page=ctx.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
    page.goto(srv.base+'/office/')
    page.fill('#login-tenant','demo');page.fill('#login-user','owner');page.fill('#login-password',OWNER_PW)
    first_step=int(time.time())//30+1
    page.fill('#login-totp',auth.totp_at(srv.env['_TOTP'],first_step))
    page.click('#login-submit');expect(page.locator('#today-figures')).to_be_visible()
    page.click('#office-tab-intelligence');page.locator('#transfer-planner summary').click()
    page.fill('#transfer-text','AI näidisladu -> Illu; AI-POT; 6 kg\nIllu -> Tiiger; AI-POT; 2 kg')
    page.click('#transfer-preview')
    expect(page.locator('#transfer-review')).to_contain_text('10 kg → 4 kg')
    expect(page.locator('#transfer-review')).to_contain_text('6 kg → 4 kg')
    expect(page.locator('#transfer-confirm')).to_be_disabled()
    # Real server preparation survives reload; simulate loss before or after actual post.
    def lost(route):
        if committed:
            response=route.fetch()
            assert response.status==201
        route.abort()
    page.route('**/api/v1/admin/ai/transfers/confirm-intent',lost,times=1)
    page.check('#transfer-human-confirm');page.click('#transfer-confirm')
    expect(page.locator('#transfer-recover')).to_be_visible()
    expect(page.locator('#transfer-text')).to_be_disabled()
    # Only an opaque key is persisted; not names, quantities or credentials.
    storage=page.evaluate("Object.entries(localStorage).filter(([k])=>k.startsWith('axar.transfer.pending.v1:'))")
    assert len(storage)==1 and len(storage[0][1])==36
    page.reload()
    # Office authentication is memory-only, so prove actual re-login.
    page.fill('#login-tenant','demo');page.fill('#login-user','owner');page.fill('#login-password',OWNER_PW)
    # TOTP is one-use per counter. Wait until the next accepted counter.
    time.sleep(max(0,first_step*30-time.time()+0.3))
    page.fill('#login-totp',auth.totp_at(srv.env['_TOTP'],max(first_step+1,int(time.time())//30+1)))
    page.click('#login-submit')
    if not committed:
        expect(page.locator('#transfer-confirm')).to_have_text('Proovi sama kinnitust uuesti')
        assert httpx.get(srv.base+'/api/v1/admin/ai/transfers/history',headers=srv.owner_headers).json()['batches']==[]
        page.click('#transfer-confirm')
    expect(page.locator('#transfer-review')).to_contain_text('Siirded kinnitatud: 2 liikumist.')
    expect(page.locator('#transfer-history')).to_contain_text('2 siiret')
    page.locator('#transfer-history summary').click()
    expect(page.locator('#transfer-history')).to_contain_text('Näidiskartul')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth+1')
    page.screenshot(path='/tmp/AXAR-transfer-mobile.png',full_page=True)
    r=httpx.get(srv.base+'/api/v1/admin/ai/transfers/history',headers=srv.owner_headers)
    assert r.status_code==200 and len(r.json()['batches'])==1
    assert not errors,errors
    ctx.close()


def test_order_advice_opens_actual_transfer_review_then_recalculates(browser,auth_server):
    srv=auth_server;wh=_seed_stock(srv)
    r=httpx.post(srv.base+'/api/v1/admin/locations',headers=srv.owner_headers,json={'code':'ILLU','name':'Illu'})
    assert r.status_code==201,r.text
    dst=r.json()['warehouses'][0]['id']
    item=next(x for x in httpx.get(srv.base+'/api/v1/inventory/items',headers=srv.owner_headers).json() if x['sku']=='AI-POT')['id']
    for w,minimum,target in [(wh,2,4),(dst,3,5)]:
        r=httpx.put(srv.base+'/api/v1/inventory/levels',headers=srv.owner_headers,json={'warehouse_id':w,'lines':[{'item_id':item,'min_qty_micro':minimum*1000000,'target_qty_micro':target*1000000,'was_min':None,'was_target':None}]})
        assert r.status_code==200,r.text
    ctx=browser.new_context(viewport={'width':390,'height':844});page=ctx.new_page()
    page.goto(srv.base+'/office/')
    page.fill('#login-tenant','demo');page.fill('#login-user','owner');page.fill('#login-password',OWNER_PW)
    page.fill('#login-totp',auth.totp_at(srv.env['_TOTP'],int(time.time())//30+1));page.click('#login-submit')
    expect(page.locator('#today-figures')).to_be_visible();page.locator('[data-waits=rebalance]').click()
    expect(page.locator('#ai-rebalance')).to_contain_text('5 kg')
    # The ordinary procurement screen also leads directly to the same advice.
    page.click('[data-tab="invoices"]');page.click('[data-tab=stock]')
    page.click('#ord-open');page.click('#ord-rebalance')
    expect(page.locator('#ai-rebalance')).to_contain_text('5 kg')
    page.click('#ai-prepare-rebalance');expect(page.locator('#transfer-review')).to_contain_text('10 kg → 5 kg')
    expect(page.locator('#transfer-confirm')).to_be_disabled()
    page.check('#transfer-human-confirm');page.click('#transfer-confirm')
    expect(page.locator('#transfer-review')).to_contain_text('Siirded kinnitatud: 1 liikumist.')
    page.click('#ai-read-order_advice');expect(page.locator('#ai-output')).to_contain_text('pole tellimisvajadust')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth+1')
    ctx.close()
