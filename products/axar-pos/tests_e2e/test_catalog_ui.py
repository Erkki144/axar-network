"""P1-1a in the real browser against a real server (docs/DELIVERY_ROADMAP.md P1-1a).

1. The office adds "Seljanka" at 6,50 €: it is not sold anywhere yet.
2. The proposer cannot approve the price (four eyes); a second person can.
3. The till shows the product without a reload (live event) at 6,50 €.
4. Outlet B gets its own price list; its price 6,90 € is proposed in the office,
   approved by the second person, and the outlet-B till shows 6,90 € while
   outlet A keeps 6,50 €.
5. A later base price change does not touch an earlier sale; R14 stays green.
"""

from __future__ import annotations

import sqlite3
import uuid

import httpx
import pytest
from playwright.sync_api import expect

from conftest import Server

SECOND = {"X-Tenant-ID": "demo", "X-Cashier-ID": "mari", "X-Role": "manager"}   # the other person


@pytest.fixture
def shop(browser, tmp_path):
    srv = Server(tmp_path)
    con = sqlite3.connect(srv.env["AXAR_POS_DATABASE_URL"].removeprefix("sqlite:///"))
    cur = con.execute("INSERT INTO locations (tenant_id, code, name) VALUES ('demo', 'SADAM', 'Sadama kohvik')")
    con.execute("INSERT INTO registers (tenant_id, location_id, code, name, active, receipt_floor) "
                "VALUES ('demo', ?, 'SADAM1', 'Sadama kassa', 1, 1)", (cur.lastrowid,))
    con.commit()
    con.close()
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    p = ctx.new_page()
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.on("dialog", lambda d: d.accept())
    p.srv = srv
    yield p
    assert errors == [], errors
    ctx.close()
    srv.stop()


def second(srv, method, path, body=None):
    h = {**SECOND, "Idempotency-Key": str(uuid.uuid4())}
    r = httpx.request(method, f"{srv.base}{path}", json=body, headers=h, timeout=5)
    assert r.status_code in (200, 201), r.text
    return r.json()


def pending(srv):
    return second(srv, "GET", "/api/v1/pricing/prices/pending")


def tile(p, name):
    return p.locator("#product-grid .product", has_text=name)


def test_new_product_four_eyes_live_till_and_outlet_price(shop):
    p, srv = shop, shop.srv
    p.goto(f"{srv.base}/office/")                                      # #76: office is its own application
    p.click("#office-tab-catalog")

    # 1. new product: a proposal, not sold yet
    p.fill("#new-sku", "SELJ")
    p.fill("#new-name", "Seljanka")
    p.fill("#new-price", "6,50")
    p.click("#new-submit")
    expect(p.locator("#cat-pending")).to_contain_text("Seljanka · Põhihind: 6,50 €")
    assert not any(x["sku"] == "SELJ" for x in srv.api("/api/v1/products"))

    # 2. four eyes: the proposer (this browser) cannot approve
    row = p.locator("#cat-pending li[data-version]").first
    row.locator(".cat-approve").click()
    expect(row).to_contain_text("Enda esitatud hinda ei saa kinnitada")
    second(srv, "POST", f"/api/v1/pricing/prices/{pending(srv)[0]['id']}/approve", {})

    # 3. the till (its own application) shows it
    p.goto(f"{srv.base}/one/")
    expect(tile(p, "Seljanka")).to_contain_text("6,50 €", timeout=10_000)

    # 4. outlet B: own price list, own price
    p.goto(f"{srv.base}/office/")
    p.click("#office-tab-catalog")
    p.fill("#list-name", "Sadam")
    p.click("#list-submit")
    lists = second(srv, "GET", "/api/v1/pricing/lists")
    sadam = next(x for x in lists if x["name"] == "Sadam")["id"]
    outlet = next(o for o in second(srv, "GET", "/api/v1/pricing/outlets") if o["code"] == "SADAM")["id"]
    p.select_option(f'tr[data-outlet="{outlet}"] select.outlet-list', str(sadam))
    p.fill("#cat-search", "Seljanka")
    p.locator(".cat-open", has_text="Seljanka").click()
    p.fill(f'#cat-prices tr[data-list="{sadam}"] .cat-new-price', "6,90")
    p.fill("#price-reason", "sadama hind")
    p.click("#price-submit")
    expect(p.locator("#cat-pending")).to_contain_text("Seljanka · Sadam: 6,90 €")
    second(srv, "POST", f"/api/v1/pricing/prices/{pending(srv)[0]['id']}/approve", {})

    regs = {r["code"]: r["id"] for r in srv.api("/api/v1/registers")}
    p.goto(f"{srv.base}/one/")
    p.wait_for_selector("#product-grid .product")
    p.goto(f"{srv.base}/one/?kassa=SADAM1"); p.wait_for_selector("#product-grid .product")
    expect(tile(p, "Seljanka")).to_contain_text("6,90 €", timeout=10_000)
    p.goto(f"{srv.base}/one/?kassa=KASSA1"); p.wait_for_selector("#product-grid .product")
    expect(tile(p, "Seljanka")).to_contain_text("6,50 €", timeout=10_000)

    # 5. an earlier sale keeps its price after a base price change
    pid = next(x["id"] for x in srv.api("/api/v1/products") if x["sku"] == "SELJ")
    second(srv, "POST", "/api/v1/drawer/open", {"register_id": regs["KASSA1"], "opening_float_cents": 5000})
    sale = second(srv, "POST", "/api/v1/sales/cash", {"register_id": regs["KASSA1"], "tendered_cents": 650,
                                                      "lines": [{"product_id": pid, "quantity": 1}]})
    v = httpx.post(f"{srv.base}/api/v1/pricing/prices", json={"product_id": pid, "price_cents": 700},
                   headers={"X-Tenant-ID": "demo", "X-Cashier-ID": "kassa1", "X-Role": "manager"}, timeout=5).json()
    second(srv, "POST", f"/api/v1/pricing/prices/{v['id']}/approve", {})
    expect(tile(p, "Seljanka")).to_contain_text("7,00 €", timeout=10_000)
    assert second(srv, "GET", f"/api/v1/sales/{sale['id']}")["lines"][0]["unit_price_cents"] == 650
    rep = second(srv, "GET", "/api/v1/admin/reconciliation")
    r14 = next(c for c in rep["checks"] if c["check"] == "R14.sale_prices")
    assert r14["status"] == "ok" and r14["problem_count"] == 0


def test_office_adds_variants_and_the_till_asks_which_one(shop):
    """Owner 08.12 (modifikaatorid): "Latte" → "kaerapiim" / "tavaline piim", each its own price."""
    p, srv = shop, shop.srv
    p.goto(f"{srv.base}/office/")
    p.click("#office-tab-catalog")
    p.fill("#cat-search", "Latte")
    p.locator(".cat-open", has_text="Latte").first.click()
    expect(p.locator("#cat-variants")).to_contain_text("Variante pole")
    for label, price in (("tavaline piim", "4,50"), ("kaerapiim", "5,00")):
        p.fill("#variant-label", label)
        p.fill("#variant-price", price)
        p.click("#variant-add")
        expect(p.locator("#cat-variants")).to_contain_text(f"Variant „{label}“ lisatud")
    expect(p.locator(".variant-admin-list li")).to_have_count(2)
    p.fill("#variant-label", "KAERAPIIM")                              # the same name again
    p.fill("#variant-price", "5,10")
    p.click("#variant-add")
    expect(p.locator("#variant-msg")).not_to_be_empty()
    for v in pending(srv):                                             # the second person approves
        second(srv, "POST", f"/api/v1/pricing/prices/{v['id']}/approve", {})

    till = p.context.new_page()
    till.goto(f"{srv.base}/one/")
    latte = tile(till, "Latte")
    expect(latte).to_contain_text("alates 4,50 €")
    expect(tile(till, "kaerapiim")).to_have_count(0)                   # chosen in the dialog, not a tile
    latte.click()
    expect(till.locator(".variant-option")).to_have_count(2)
    till.locator('.variant-option[data-variant="kaerapiim"]').click()
    expect(till.locator("body")).to_contain_text("Latte · kaerapiim")
    expect(till.locator("#modal")).to_be_hidden()


def test_menu_studio_one_product_many_groups_and_rollback(shop):
    p,srv=shop,shop.srv
    p.goto(f'{srv.base}/office/'); p.click('#office-tab-menu')
    expect(p.locator('#menu-version')).to_contain_text('Mustand 0')
    pid=next(x['id'] for x in srv.api('/api/v1/products') if x['sku']=='KOHV')
    for i,name in enumerate(('Joogid','Hommik'),1):
        p.fill('#menu-group-label',name); p.click('#menu-add-group')
        expect(p.locator('#menu-version')).to_contain_text(f'Mustand {i}')
    for i,(name,label) in enumerate((('Joogid','Kuum kohv'),('Hommik','<img src=x onerror=alert(1)>')),3):
        p.select_option('#menu-placement-group',label=name); p.select_option('#menu-product',str(pid))
        p.fill('#menu-label',label); p.click('#menu-add-product')
        expect(p.locator('#menu-version')).to_contain_text(f'Mustand {i}')
    expect(p.locator('#menu-published')).to_be_empty()
    p.click('#menu-publish'); expect(p.locator('#menu-version')).to_contain_text('avaldatud 4')
    expect(p.locator('#menu-published')).to_contain_text('Kuum kohv')
    expect(p.locator('#menu-published')).to_contain_text('<img src=x onerror=alert(1)>')
    expect(p.locator('#menu-published img')).to_have_count(0)
    loc=int(p.locator('#menu-outlet').input_value()); original=second(srv,'GET',f'/api/v1/catalog/menu/{loc}')['published']
    p.locator('#menu-tree li',has_text='Kuum kohv').locator('button',has_text='Eemalda nupp').first.click()
    expect(p.locator('#menu-version')).to_contain_text('Mustand 5')
    expect(p.locator('#menu-published')).to_contain_text('Kuum kohv')
    p.click('#menu-publish'); expect(p.locator('#menu-version')).to_contain_text('avaldatud 5')
    p.click('#menu-fold-published > summary'); p.select_option('#menu-history','4'); p.click('#menu-restore')
    expect(p.locator('#menu-version')).to_contain_text('Mustand 6')
    p.click('#menu-publish'); expect(p.locator('#menu-version')).to_contain_text('avaldatud 6')
    current=second(srv,'GET',f'/api/v1/catalog/menu/{loc}')['published']
    assert current['layout']==original['layout'] and current['id']!=original['id']
    assert len({x['product_id'] for x in current['layout']['placements']})==1
    p.reload(); p.click('#office-tab-menu'); expect(p.locator('#menu-version')).to_contain_text('avaldatud 6')


def test_product_card_where_used_keeps_draft_and_published_distinct(shop):
    p, srv = shop, shop.srv
    product=next(x for x in second(srv,'GET','/api/v1/catalog/products') if x['sku']=='KOHV')
    places=second(srv,'GET','/api/v1/pricing/outlets')
    origin=next(x for x in places if x['code']!='SADAM')
    other=next(x for x in places if x['code']=='SADAM')
    def draft(location, version, label):
        return second(srv,'PUT',f"/api/v1/catalog/menu/{location['id']}", {
            'expected_version':version,'layout':{'groups':[{'key':'g','label':'Joogid'}],
            'placements':[{'key':'one','group_key':'g','product_id':product['id'],'label':label}]}})
    draft(origin,0,'Kohv hommikul')
    second(srv,'POST',f"/api/v1/catalog/menu/{origin['id']}/publish",{'version':1})
    draft(origin,1,'<img src=x onerror=alert(1)>')
    draft(other,0,'Sadama kohv')
    p.goto(f'{srv.base}/office/'); p.click('#office-tab-catalog')
    p.locator('.cat-open',has_text='KOHV ·').click()
    panel=p.locator('#cat-menu-usage')
    expect(panel).to_contain_text('Kus müüakse?')
    first=panel.locator(f'tr[data-location="{origin["code"]}"]')
    expect(first.locator('.menu-usage-published')).to_contain_text('Kohv hommikul')
    expect(first.locator('.menu-usage-draft')).to_contain_text('<img src=x onerror=alert(1)>')
    expect(panel.locator('img')).to_have_count(0)
    expect(first.locator('.menu-usage-offer')).to_contain_text('2,50')
    secondrow=panel.locator('tr[data-location="SADAM"]')
    expect(secondrow.locator('.menu-usage-published')).to_contain_text('Avaldamata')
    expect(secondrow.locator('.menu-usage-draft')).to_contain_text('Sadama kohv')
    p.fill('#card-name','Salvestamata nimi')
    second(srv,'POST',f"/api/v1/catalog/menu/{other['id']}/publish",{'version':1})
    p.click('#cat-menu-refresh')
    expect(secondrow.locator('.menu-usage-published')).to_contain_text('Sadama kohv')
    expect(p.locator('#card-name')).to_have_value('Salvestamata nimi')


def test_published_menu_drives_real_till_without_duplicate_products(shop):
    from test_cashier_ui import open_drawer, wait_quote, pay
    from test_open_bill_price_ui import reprice
    from test_menu_stays_current_ui import mark_sold_out
    p, srv = shop, shop.srv
    location = next(x for x in second(srv,'GET','/api/v1/pricing/outlets') if x['code'] != 'SADAM')
    pid = next(x['id'] for x in srv.api('/api/v1/products') if x['sku']=='KOHV')
    url = f'/api/v1/catalog/menu/{location["id"]}'
    doc = {'groups':[{'key':'drinks','label':'Joogid'}, {'key':'hot','parent_key':'drinks','label':'Kuumad'},
                     {'key':'morning','label':'Hommik'}],
           'placements':[{'key':'hot-coffee','group_key':'hot','product_id':pid,'label':'Kuum kohv'},
                         {'key':'other-coffee','group_key':'morning','product_id':pid,'label':'<img src=x onerror=alert(1)>'}]}
    p.goto(f'{srv.base}/one/'); open_drawer(p)
    expect(tile(p,'Päevasupp')).to_be_visible()
    second(srv,'PUT',url,{'expected_version':0,'layout':doc})
    expect(tile(p,'Päevasupp')).to_be_visible()
    second(srv,'POST',url+'/publish',{'version':1})
    grid=p.locator('#product-grid')
    expect(grid.locator('.product')).to_have_count(2)
    expect(grid.locator('img')).to_have_count(0)
    expect(tile(p,'Kuum kohv')).to_be_visible()
    expect(tile(p,'<img src=x onerror=alert(1)>')).to_be_visible()
    expect(p.locator('#menu-revision')).to_contain_text('1')
    assert grid.locator('.product').evaluate_all('(xs)=>xs.map(x=>Number(x.dataset.product))') == [pid,pid]
    p.locator('#category-bar button',has_text='Joogid').first.click()
    expect(grid.locator('.product:visible')).to_have_count(1)
    expect(tile(p,'Kuum kohv')).to_be_visible()
    p.locator('#category-bar button',has_text='Kõik').click()
    grid.locator('[data-placement="hot-coffee"]').click()
    wait_quote(p)
    grid.locator('[data-placement="other-coffee"]').click()
    wait_quote(p)
    expect(p.locator('#basket-count')).to_have_text('2')
    p.fill('#product-search','Kohv'); p.press('#product-search','Enter'); wait_quote(p)
    expect(p.locator('#basket-count')).to_have_text('3')
    pay(p,'10,00')
    expect(p.locator('#change-due')).to_have_text('Tagasi 2,50 €')
    [sale] = srv.api('/api/v1/sales')
    assert sale['total_cents'] == 750
    p.click('#next-customer')
    p.fill('#product-search','')
    reprice(srv,'Kohv',410)
    expect(grid.locator('.product-price')).to_have_text(['4,10 €','4,10 €'])
    mark_sold_out(srv,'Kohv')
    expect(grid.locator('.product-price')).to_have_text(['OTSAS · 4,10 €','OTSAS · 4,10 €'])
    # A failed publication read is not proof of no publication. Retain the last
    # verified layout and show a warning, not a legacy menu for this outlet.
    p.route('**/api/v1/menu?*',lambda route:route.fulfill(status=503,json={'error':'unavailable'}))
    reprice(srv,'Kohv',420)
    expect(p.locator('#menu-problem')).to_be_visible()
    expect(grid.locator('.product')).to_have_count(2)
    p.unroute('**/api/v1/menu?*')
    reprice(srv,'Kohv',430)
    expect(p.locator('#menu-problem')).to_be_hidden()
    expect(grid.locator('.product-price')).to_have_text(['OTSAS · 4,30 €','OTSAS · 4,30 €'])
    other = p.context.new_page(); other.goto(f'{srv.base}/one/?kassa=SADAM1')
    expect(tile(other,'Päevasupp')).to_be_visible()
    expect(other.locator('#product-grid [data-placement]')).to_have_count(0)
    other.close()


def test_failed_initial_menu_read_never_guesses_a_legacy_layout(shop):
    p, srv = shop, shop.srv
    p.route('**/api/v1/menu?*',lambda route:route.fulfill(status=503,json={'error':'unavailable'}))
    p.goto(f'{srv.base}/one/')
    expect(p.locator('#view-root')).to_contain_text('Viga 503')                 # said as every failed start (F128)
    expect(p.locator('#product-grid .product')).to_have_count(0)
    p.unroute('**/api/v1/menu?*')
    p.locator('#view-root button',has_text='Proovi uuesti').click()
    expect(tile(p,'Kohv')).to_be_visible()
    expect(p.locator('#menu-revision')).to_contain_text('tooterühmade vaade')



def test_known_menu_never_falls_back_to_other_outlet_or_older_revision(shop):
    p,srv=shop,shop.srv
    loc=next(x for x in second(srv,'GET','/api/v1/pricing/outlets') if x['code']!='SADAM')
    pid=next(x['id'] for x in srv.api('/api/v1/products') if x['sku']=='KOHV')
    url=f"/api/v1/catalog/menu/{loc['id']}"
    doc={'groups':[{'key':'g','label':'Joogid'}],'placements':[{'key':'k','group_key':'g','product_id':pid,'label':'Vana nupp'}]}
    second(srv,'PUT',url,{'expected_version':0,'layout':doc})
    old=second(srv,'POST',url+'/publish',{'version':1})
    doc['placements'][0]['label']='Uus nupp'
    second(srv,'PUT',url,{'expected_version':1,'layout':doc})
    current=second(srv,'POST',url+'/publish',{'version':2})
    p.goto(f'{srv.base}/one/')
    expect(p.locator('#menu-revision')).to_contain_text('versioon 2')
    for i,bad in enumerate(({'location_id':loc['id'],'published':old},
                {'location_id':loc['id'],'published':None},
                {'location_id':loc['id']+1000,'published':current},
                {'location_id':loc['id'],'published':{**current,'layout_hash':'0'*64}})):
        p.route('**/api/v1/menu?*',lambda route:route.fulfill(json=bad))
        from test_open_bill_price_ui import reprice
        reprice(srv,'Kohv',410+i)
        expect(p.locator('#menu-problem')).to_be_visible()
        expect(p.locator('#menu-revision')).to_contain_text('versioon 2')
        expect(p.locator('#product-grid .product-name')).to_have_text('Uus nupp')
        p.unroute('**/api/v1/menu?*')
        p.locator('#menu-problem button').click()
        expect(p.locator('#menu-problem')).to_be_hidden()


def test_menu_placements_keep_variants_and_unplaced_barcode_canonical(shop):
    from test_cashier_ui import open_drawer, wait_quote
    from test_till_barcode_ui import office, give, scan, SOUP
    p,srv = shop,shop.srv
    loc=next(x for x in second(srv,'GET','/api/v1/pricing/outlets') if x['code']!='SADAM')
    base=next(x for x in srv.api('/api/v1/products') if x['name']=='Latte')
    v=office(srv,'POST',f'/{base["id"]}/variants',{'label':'Kaer','base_price_cents':500})
    for pv in pending(srv):
        second(srv,'POST',f"/api/v1/pricing/prices/{pv['id']}/approve",{})
    variant=v['product']['id']
    give(srv,'Päevasupp',SOUP)
    url=f"/api/v1/catalog/menu/{loc['id']}"
    doc={'groups':[{'key':'g','label':'Kohvijook'}],
         'placements':[{'key':'base','group_key':'g','product_id':base['id'],'label':'Vali piim'},
                       {'key':'variant','group_key':'g','product_id':variant,'label':'Kaer kohe'}]}
    second(srv,'PUT',url,{'expected_version':0,'layout':doc})
    second(srv,'POST',url+'/publish',{'version':1})
    p.goto(f'{srv.base}/one/'); open_drawer(p)
    expect(p.locator('#product-grid .product')).to_have_count(2)
    expect(tile(p,'Kaer kohe')).to_contain_text('5,00 €')
    tile(p,'Kaer kohe').click(); wait_quote(p)
    tile(p,'Vali piim').click()
    expect(p.locator('.variant-option')).to_have_count(1)
    p.locator('.variant-option').click(); wait_quote(p)
    scan(p,SOUP); wait_quote(p)
    expect(p.locator('#basket-count')).to_have_text('3')
    assert p.locator('#basket-items .cart-row').count()==2
    expect(p.locator('#basket-items')).to_contain_text('Latte · Kaer')
    expect(p.locator('#basket-items')).to_contain_text('Päevasupp')


def test_reuse_menu_preview_protects_local_draft_and_publication(shop):
    p,srv=shop,shop.srv
    places=second(srv,'GET','/api/v1/pricing/outlets')
    origin=next(x for x in places if x['code']!='SADAM')
    target=next(x for x in places if x['code']=='SADAM')
    pid=next(x['id'] for x in srv.api('/api/v1/products') if x['sku']=='KOHV')
    src=f"/api/v1/catalog/menu/{origin['id']}"; dst=f"/api/v1/catalog/menu/{target['id']}"
    def save(url,v,label):
        return second(srv,'PUT',url,{'expected_version':v,'layout':{'groups':[{'key':'g','label':'Joogid'}],
            'placements':[{'key':'p','group_key':'g','product_id':pid,'label':label}]}})
    save(src,0,'<img src=x onerror=alert(1)>'); old=second(srv,'POST',src+'/publish',{'version':1})
    save(src,1,'Uus allikas'); second(srv,'POST',src+'/publish',{'version':2})
    save(dst,0,'Sadama nupp'); published=second(srv,'POST',dst+'/publish',{'version':1})
    p.goto(f'{srv.base}/office/'); p.click('#office-tab-menu')
    p.select_option('#menu-outlet',str(target['id']))
    expect(p.locator('#menu-version')).to_contain_text('avaldatud 1')
    p.click('#menu-fold-reuse > summary')
    p.select_option('#menu-reuse-source',str(origin['id']))
    p.select_option('#menu-reuse-version','1')
    p.click('#menu-reuse-inspect')
    preview=p.locator('#menu-reuse-preview')
    expect(preview).to_contain_text('Sadama nupp')
    expect(preview).to_contain_text('<img src=x onerror=alert(1)>')
    expect(preview).not_to_contain_text('Uus allikas')
    expect(preview.locator('img')).to_have_count(0)
    expect(p.locator('#menu-reuse-offers')).to_contain_text('2,50')
    assert second(srv,'GET',dst)['draft']['version']==1
    save(dst,1,'Teine juhataja')
    p.click('#menu-reuse-apply')
    expect(preview).to_contain_text('Koosta uus eelvaade')
    assert second(srv,'GET',dst)['draft']['version']==2
    p.click('#menu-reuse-inspect')
    expect(preview).to_contain_text('Teine juhataja')
    p.click('#menu-reuse-apply')
    expect(p.locator('#menu-version')).to_contain_text('Mustand 3')
    expect(p.locator('#menu-tree')).to_contain_text('<img src=x onerror=alert(1)>')
    expect(p.locator('#menu-published')).to_contain_text('Sadama nupp')
    assert second(srv,'GET',dst)['published']==published
    p.click('#menu-publish')
    expect(p.locator('#menu-version')).to_contain_text('avaldatud 3')
    assert second(srv,'GET',dst)['published']['layout']==old['layout']


def test_linked_menu_update_keeps_local_button_and_requires_separate_publish(shop):
    p,srv=shop,shop.srv
    places=second(srv,'GET','/api/v1/pricing/outlets')
    origin=next(x for x in places if x['code']!='SADAM')
    target=next(x for x in places if x['code']=='SADAM')
    pid=next(x['id'] for x in srv.api('/api/v1/products') if x['sku']=='KOHV')
    src=f"/api/v1/catalog/menu/{origin['id']}"; dst=f"/api/v1/catalog/menu/{target['id']}"
    def save(url,v,group,label):
        return second(srv,'PUT',url,{'expected_version':v,'layout':{'groups':[{'key':'g','label':group}],
            'placements':[{'key':'p','group_key':'g','product_id':pid,'label':label}]}})
    save(src,0,'Joogid','Kohv');second(srv,'POST',src+'/publish',{'version':1})
    p.goto(f'{srv.base}/office/'); p.click('#office-tab-menu')
    p.select_option('#menu-outlet',str(target['id']))
    expect(p.locator('#menu-version')).to_contain_text('Mustand 0')
    p.click('#menu-fold-reuse > summary')
    def preview(revision,mode):
        p.select_option('#menu-reuse-source',str(origin['id']))
        p.select_option('#menu-reuse-version',str(revision))
        p.select_option('#menu-reuse-mode',mode)
        p.click('#menu-reuse-inspect')
        expect(p.locator('#menu-reuse-preview')).to_contain_text(f'Kopeeritav allika v{revision}')
    preview(1,'link')
    p.click('#menu-reuse-apply')
    expect(p.locator('#menu-version')).to_contain_text('Mustand 1')
    expect(p.locator('#menu-reuse')).to_contain_text('Seotud alus:')
    # Actual Office creates a local override.
    p.locator('#menu-tree').get_by_role('button',name='Muuda nimetust').click()
    p.get_by_label('Nupu tekst',exact=True).first.fill('Sadama kohv')
    p.locator('#menu-tree').get_by_role('button',name='Salvesta',exact=True).click()
    expect(p.locator('#menu-version')).to_contain_text('Mustand 2')
    p.click('#menu-publish');expect(p.locator('#menu-version')).to_contain_text('avaldatud 2')
    old=second(srv,'GET',dst)['published']
    save(src,1,'Kuumad','Kohv');second(srv,'POST',src+'/publish',{'version':2})
    preview(2,'rebase')
    box=p.locator('#menu-reuse-preview')
    expect(box).to_contain_text('Pakutav ühendatud mustand')
    expect(box).to_contain_text('Kuumad')
    expect(box).to_contain_text('Sadama kohv')
    p.click('#menu-reuse-apply')
    expect(p.locator('#menu-version')).to_contain_text('Mustand 3')
    expect(p.locator('#menu-tree')).to_contain_text('Kuumad')
    expect(p.locator('#menu-tree')).to_contain_text('Sadama kohv')
    assert second(srv,'GET',dst)['published']==old
    save(src,2,'Kuumad','Uus nimi');second(srv,'POST',src+'/publish',{'version':3})
    preview(3,'rebase')
    expect(p.locator('#menu-reuse-conflicts')).to_contain_text('Sadama kohv')
    expect(p.locator('#menu-reuse-conflicts')).to_contain_text('Uus nimi')
    expect(p.locator('#menu-reuse-apply')).to_be_disabled()
    assert second(srv,'GET',dst)['draft']['version']==3
    p.click('#menu-publish');expect(p.locator('#menu-version')).to_contain_text('avaldatud 3')
    assert second(srv,'GET',dst)['published']['layout']['placements'][0]['label']=='Sadama kohv'
