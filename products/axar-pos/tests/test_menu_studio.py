"""G2: a menu publication is display configuration, not a second catalog or a sale."""
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from test_catalog_pricing import MARI, mgr, outlet_id, two_outlets, till  # noqa: F401
from test_group_defaults import group, put


def layout(product_id, *, label='Kohv'):
    return {'groups': [{'key': 'drinks', 'label': 'Joogid'},
                       {'key': 'hot', 'parent_key': 'drinks', 'label': 'Kuumad'},
                       {'key': 'morning', 'label': 'Hommik'}],
            'placements': [{'key': 'coffee-hot', 'group_key': 'hot', 'product_id': product_id, 'label': label},
                           {'key': 'coffee-morning', 'group_key': 'morning', 'product_id': product_id, 'label': 'Hommikukohv'}]}


def path(a, location='L1'):
    return f'/api/v1/catalog/menu/{outlet_id(a, location)}'


def save(m, url, doc, version, status=200):
    r = m.put(url, {'expected_version': version, 'layout': doc})
    assert r.status_code == status, r.text
    return r.json()


def publish(m, url, version, status=200):
    r = m.post(url+'/publish', {'version': version})
    assert r.status_code == status, r.text
    return r.json()


def test_menu_configuration_is_not_a_sales_group_or_money_record(a, app, two_outlets):
    from axar_pos.models import SaleLine, StockMovement, Product
    m = mgr(a, MARI); pid = a.product_id('KOHV'); first = path(a); second = path(a, 'L2')
    g = group(a, 'Tootearuanne')
    product = m.get(f'/api/v1/catalog/products/{pid}').json()
    r = m.put(f'/api/v1/catalog/products/{pid}', {'version': product['version'], 'group_id': g['id']})
    assert r.status_code == 200
    a.open_drawer(); sold = a.sell([('KOHV', 1)], 250).json()
    old = a.get(f"/api/v1/sales/{sold['id']}").json()
    def financial():
        with app.state.session_factory() as s:
            return list(s.execute(select(SaleLine.id, SaleLine.product_id, SaleLine.unit_price_cents))), list(s.execute(select(StockMovement.id, StockMovement.qty_micro, StockMovement.value_cents))), list(s.execute(select(Product.id, Product.price_cents)))
    before = financial()
    draft = save(m, first, layout(pid), 0)
    assert draft['version'] == 1
    assert m.get(first).json()['published'] is None
    assert a.get('/api/v1/menu?register_id='+str(a.register_id('R1'))).json()['published'] is None
    one = publish(m, first, 1)
    assert publish(m, first, 1) == one
    save(m, second, layout(pid, label='Sadama kohv'), 0); publish(m, second, 1)
    live = a.get('/api/v1/menu?register_id='+str(a.register_id('R1'))).json()
    assert live['published'] == one
    assert [p['product_id'] for p in one['layout']['placements']] == [pid, pid]
    assert [p['id'] for p in live['products']] == [pid]
    put(a, g, name='Uus aruanne')
    assert a.get('/api/v1/menu?register_id='+str(a.register_id('R1'))).json()['published'] == one
    assert a.get('/api/v1/menu?register_id='+str(a.register_id('R3'))).json()['published']['layout']['placements'][0]['label'] == 'Sadama kohv'
    save(m, first, layout(pid, label='Uus nupp'), 1)
    assert m.get(first).json()['published'] == one
    two = publish(m, first, 2)
    assert two['revision'] == 2
    assert publish(m, first, 1) == one  # old response replay never rolls the live pointer back
    assert m.get(first).json()['published'] == two
    assert financial() == before
    assert a.get(f"/api/v1/sales/{old['id']}").json() == old
    assert till(a)['KOHV']['price_cents'] == 250


def test_menu_rejects_bad_tree_wrong_tenant_and_stale_changes(a, b):
    m=mgr(a,MARI); url=path(a); pid=a.product_id('KOHV'); doc=layout(pid)
    invalid = layout(pid); invalid['groups'][0]['parent_key']='hot'
    save(m,url,invalid,0,422)
    invalid = layout(pid); invalid['groups'][1]['parent_key']='missing'
    save(m,url,invalid,0,422)
    invalid=layout(pid); invalid['placements'].append({**invalid['placements'][0], 'key':'duplicate'})
    save(m,url,invalid,0,422)
    save(m,url,layout(b.product_id('B-SECRET')),0,404)
    assert m.get(path(b)).status_code==404
    save(m,url,doc,0)
    assert save(m,url,doc,0)['version']==1  # lost response retry
    save(m,url,layout(pid,label='Other'),0,409)
    save(m,url,layout(pid,label='New'),1)
    publish(m,url,1,409)
    assert m.get(url).json()['published'] is None
    publish(m,url,2)


def test_menu_parallel_publication_is_one_revision(a):
    m=mgr(a,MARI); url=path(a); save(m,url,layout(a.product_id('KOHV')),0)
    with ThreadPoolExecutor(4) as pool:
        got=list(pool.map(lambda _:publish(m,url,1), range(4)))
    assert len({x['id'] for x in got})==1
    assert m.get(url).json()['published']==got[0]


def test_menu_draft_can_prepare_product_without_price_but_cannot_publish(a):
    m=mgr(a,MARI); url=path(a)
    p=m.post('/api/v1/catalog/products',{'name':'Uus','base_price_cents':500}).json()['product']
    save(m,url,layout(p['id']),0)
    publish(m,url,1,422)
    assert m.get(url).json()['published'] is None


def test_menu_live_product_status_is_not_frozen_as_a_price(a):
    from test_catalog_pricing import propose, approve
    m=mgr(a,MARI); pid=a.product_id('KOHV'); url=path(a)
    save(m,url,layout(pid),0); published=publish(m,url,1)
    v=propose(a,pid,350); assert approve(a,v['id']).status_code==200
    live=a.get('/api/v1/menu?register_id='+str(a.register_id('R1'))).json()
    assert live['published']==published and live['products'][0]['price_cents']==350
    p=m.get(f'/api/v1/catalog/products/{pid}').json()
    assert m.put(f'/api/v1/catalog/products/{pid}',{'version':p['version'],'active':False}).status_code==200
    live=a.get('/api/v1/menu?register_id='+str(a.register_id('R1'))).json()
    assert live['published']==published and live['products']==[] and live['unavailable_product_ids']==[pid]


def test_menu_concurrent_edits_fail_closed(a):
    m=mgr(a,MARI); url=path(a); pid=a.product_id('KOHV')
    save(m,url,layout(pid),0)
    with ThreadPoolExecutor(2) as pool:
        got=list(pool.map(lambda label:m.put(url,{'expected_version':1,'layout':layout(pid,label=label)}), ['A','B']))
    assert sorted(x.status_code for x in got)==[200,409]
    actual=m.get(url).json()['draft']
    assert actual==next(x.json() for x in got if x.status_code==200)
    assert actual['version']==2


def test_menu_publication_orm_is_append_only(a,app):
    from axar_pos.models import MenuPublication, AppendOnlyViolation
    m=mgr(a,MARI); url=path(a); save(m,url,layout(a.product_id('KOHV')),0); pub=publish(m,url,1)
    with app.state.session_factory() as s:
        row=s.get(MenuPublication,pub['id']); row.layout='{}'
        with pytest.raises(AppendOnlyViolation): s.flush()
        s.rollback()
    assert m.get(url).json()['published']==pub


def test_menu_rollback_is_a_new_revision_and_never_rewrites_history(a,app):
    from axar_pos.models import AuthEvent
    m=mgr(a,MARI); url=path(a); pid=a.product_id('KOHV')
    save(m,url,layout(pid),0); first=publish(m,url,1)
    save(m,url,layout(pid,label='Teine'),1); second=publish(m,url,2)
    historic=m.get(url+'/versions/1').json(); assert historic==first
    save(m,url,historic['layout'],2); third=publish(m,url,3)
    assert third['layout']==first['layout'] and third['id']!=first['id']
    assert m.get(url+'/versions/2').json()==second
    assert publish(m,url,1)==first
    assert m.get(url).json()['published']==third
    assert [x['revision'] for x in m.get(url).json()['history']]==[3,2,1]
    with app.state.session_factory() as s:
        rows=list(s.scalars(select(AuthEvent).where(AuthEvent.event=='menu.published').order_by(AuthEvent.id)))
        assert len(rows)==3


def test_menu_schema_rejects_price_injection_and_overdeep_tree(a):
    m=mgr(a,MARI); url=path(a); pid=a.product_id('KOHV')
    doc=layout(pid); doc['placements'][0]['price_cents']=1
    save(m,url,doc,0,422)
    deep={'groups':[{'key':str(i),'parent_key':str(i-1) if i else None,'label':str(i)} for i in range(7)],'placements':[]}
    save(m,url,deep,0,422)
    assert m.get(url).json()['draft']['version']==0


@pytest.mark.skipif(not __import__('os').environ.get('AXAR_TEST_PG'), reason='PostgreSQL RLS and grants')
def test_menu_database_rls_and_append_only_publication(a, app):
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError
    m=mgr(a,MARI); url=path(a); save(m,url,layout(a.product_id('KOHV')),0); pub=publish(m,url,1)
    with app.state.engine.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id','t-b',true)"))
        assert c.scalar(text('SELECT count(*) FROM menu_publications'))==0
        assert c.scalar(text('SELECT count(*) FROM menu_drafts'))==0
    with pytest.raises(DBAPIError):
        with app.state.engine.begin() as c:
            c.execute(text("SELECT set_config('app.tenant_id','t-a',true)"))
            c.execute(text("UPDATE menu_publications SET layout='{}' WHERE id=:id"),{'id':pub['id']})
    assert m.get(url).json()['published']==pub

# Extra synthetic proof: real inventory and money, not only an empty ledger.
from test_inventory import inv, deliver, recipe, run_worker, recon, stock_of, GROSS_10_NET  # noqa: E402,F401

def test_menu_publication_and_group_archive_do_not_touch_real_sale_cost(a,inv):
    m=mgr(a,MARI); pid=inv['supp']; url=path(a)
    deliver(inv); recipe(inv); a.open_drawer()
    g=group(a,'Aruanderühm')
    p=m.get(f'/api/v1/catalog/products/{pid}').json()
    assert m.put(f'/api/v1/catalog/products/{pid}',{'version':p['version'],'group_id':g['id']}).status_code==200
    save(m,url,layout(pid),0); pub=publish(m,url,1)
    sale=a.sell([('SUPP',2)],2*GROSS_10_NET); assert sale.status_code==201
    run_worker(inv); before=stock_of(inv,inv['potato']); rec=recon(inv)
    assert (before['qty_micro'],before['value_cents'],rec['cogs_cents'])==(9_600_000,4800,200)
    old=a.get(f"/api/v1/sales/{sale.json()['id']}").json()
    p=m.get(f'/api/v1/catalog/products/{pid}').json()
    assert m.put(f'/api/v1/catalog/products/{pid}',{'version':p['version'],'active':False}).status_code==200
    put(a,g,active=False)
    assert m.get(url).json()['published']==pub
    assert a.get('/api/v1/menu?register_id='+str(a.register_id('R1'))).json()['unavailable_product_ids']==[pid]
    run_worker(inv)
    assert stock_of(inv,inv['potato'])==before
    assert recon(inv)['cogs_cents']==200
    assert a.get(f"/api/v1/sales/{sale.json()['id']}").json()==old


def test_menu_empty_draft_cannot_accidentally_replace_working_publication(a):
    m=mgr(a,MARI); url=path(a); save(m,url,layout(a.product_id('KOHV')),0); old=publish(m,url,1)
    save(m,url,{'groups':[], 'placements':[]},1)
    publish(m,url,2,422)
    assert m.get(url).json()['published']==old


def test_product_menu_usage_separates_draft_publication_and_offer(a, b, app, two_outlets):
    from test_catalog_pricing import approve, propose
    from axar_pos.models import AuthEvent, MenuDraft, MenuPublication, SaleLine, StockMovement
    m = mgr(a, MARI); pid = a.product_id('KOHV')
    first, second = path(a), path(a, 'L2')
    save(m, first, layout(pid), 0); pub = publish(m, first, 1)
    changed = layout(pid, label='Uus nupp')
    changed['placements'].pop()
    save(m, first, changed, 1)
    save(m, second, layout(pid, label='Sadama nupp'), 0)
    endpoint = f'/api/v1/catalog/products/{pid}/menu-placements'
    def read():
        r = m.get(endpoint)
        assert r.status_code == 200, r.text
        return {x['location_code']: x for x in r.json()['locations']}
    def counters():
        with app.state.session_factory() as s:
            return tuple(s.query(model).count() for model in (MenuDraft, MenuPublication, AuthEvent, SaleLine, StockMovement))
    a.open_drawer()
    sale=a.sell([('KOHV',1)],250)
    assert sale.status_code==201,sale.text
    receipt_url=f"/api/v1/sales/{sale.json()['id']}"
    receipt=a.get(receipt_url).json()
    before = counters()
    rows = read()
    assert set(rows) == {'L1', 'L2'}
    assert rows['L1']['draft_version'] == 2 and rows['L1']['published_revision'] == 1
    assert [x['label'] for x in rows['L1']['draft_placements']] == ['Uus nupp']
    assert [x['label'] for x in rows['L1']['published_placements']] == ['Kohv', 'Hommikukohv']
    assert rows['L1']['published_placements'][0]['group_path'] == ['Joogid', 'Kuumad']
    assert rows['L2']['published_revision'] is None and rows['L2']['published_placements'] == []
    assert rows['L2']['draft_placements'][0]['label'] == 'Sadama nupp'
    assert rows['L1']['offer'] == {'status': 'available', 'price_cents': 250, 'open_price': False, 'variants': False}
    assert read()==rows and counters()==before
    assert m.get(f'/api/v1/catalog/products/{b.product_id("B-SECRET")}/menu-placements').status_code==404
    assert approve(a, propose(a,pid,350)['id']).status_code==200
    assert read()['L1']['offer']['price_cents']==350
    pl=m.post('/api/v1/pricing/lists', {'name':'Sadam'}).json()
    assert m.put(f'/api/v1/pricing/outlets/{outlet_id(a, "L2")}', {'price_list_id':pl['id']}).status_code==200
    assert approve(a, propose(a,pid,420,price_list_id=pl['id'])['id']).status_code==200
    assert read()['L2']['offer']['price_cents']==420
    assert read()['L1']['offer']['price_cents']==350
    assert a.put(f'/api/v1/registers/{a.register_id("R1")}/sold-out', {'product_id':pid,'sold_out':True}).status_code==200
    assert read()['L1']['offer']['status']=='sold_out'
    assert read()['L2']['offer']['status']=='available'
    assert approve(a, propose(a,pid,None,price_list_id=pl['id'])['id']).status_code==200
    assert read()['L2']['offer']['status']=='no_offer'
    assert read()['L2']['draft_placements'][0]['label']=='Sadama nupp'
    p=m.get(f'/api/v1/catalog/products/{pid}').json()
    assert m.put(f'/api/v1/catalog/products/{pid}', {'version':p['version'],'active':False}).status_code==200
    assert read()['L1']['offer']['status']=='inactive'
    assert m.get(first).json()['published']==pub
    assert a.get(receipt_url).json()==receipt


def test_product_menu_usage_offer_matches_canonical_till_for_variants_and_missing_price(a, app):
    from test_catalog_pricing import approve
    m=mgr(a,MARI); pid=a.product_id('KOHV')
    variant = m.post(f'/api/v1/catalog/products/{pid}/variants', {'label':'Kaerapiim','base_price_cents':375})
    assert variant.status_code==201, variant.text
    v=variant.json()['product']['id']
    def usage(p):
        r=m.get(f'/api/v1/catalog/products/{p}/menu-placements')
        assert r.status_code==200,r.text
        return r.json()['locations'][0]['offer']
    assert usage(v)['status']=='no_offer'
    assert usage(pid)['price_cents']==250
    assert approve(a,variant.json()['price_draft']['id']).status_code==200
    expected=till(a)
    for product_id in (pid,v):
        row=next(x for x in expected.values() if x['id']==product_id)
        assert usage(product_id)=={'status':'available','price_cents':row['price_cents'],
                                   'open_price':row['open_price'],'variants':row['variants']}
    # The optional filter is a projection of the SAME canonical catalog, not
    # a fork that only happens to match the price field.
    from axar_pos import catalog
    now=app.state.settings.clock(); location=outlet_id(a,'L1')
    with app.state.session_factory() as session:
        full=catalog.till_catalog(session,'t-a',location,now)
        for row in full:
            assert catalog.till_catalog(session,'t-a',location,now,product_ids={row['id']})==[row]


def test_product_menu_usage_uses_only_relevant_product_prices(a, app, two_outlets, monkeypatch):
    from axar_pos import catalog
    from axar_pos.models import Product
    pid=a.product_id('KOHV')
    with app.state.session_factory.begin() as s:
        s.add_all([Product(tenant_id='t-a',sku=f'SYN-{i}',name=f'Synthetic {i}',price_cents=100)
                   for i in range(1000)])
    resolved=[]
    original=catalog.resolve
    def track(s, tenant_id, product, location_id, at, **kw):
        resolved.append((product.id, location_id))
        return original(s, tenant_id, product, location_id, at, **kw)
    monkeypatch.setattr(catalog,'resolve',track)
    r=mgr(a,MARI).get(f'/api/v1/catalog/products/{pid}/menu-placements')
    assert r.status_code==200,r.text
    assert resolved==[(pid,x['location_id']) for x in r.json()['locations']]
    assert len(resolved)==2


def test_menu_publication_emits_one_bound_invalidation_not_draft_or_old_retry(a, app, two_outlets):
    from axar_pos.models import OutboxEvent
    m = mgr(a, MARI); pid = a.product_id('KOHV')
    first = path(a); second = path(a,'L2')
    def emitted():
        with app.state.session_factory() as s:
            import json
            from test_event_contracts import validator
            out = list(s.scalars(select(OutboxEvent).where(OutboxEvent.type=='catalog.menu.published',
                OutboxEvent.tenant_id=='t-a').order_by(OutboxEvent.recorded_seq)))
            schema = validator('catalog.menu.published.v1.schema.json')
            for x in out:
                payload = json.loads(x.payload)
                schema.validate(payload)
                assert payload == {'location_id':x.location_id, 'revision':x.aggregate_version}
            return [(x.location_id,x.aggregate_version) for x in out]
    before = emitted()
    save(m,first,layout(pid),0); assert emitted()==before
    one = publish(m,first,1)
    publish(m,first,1)
    save(m,first,layout(pid,label='Uus'),1); publish(m,first,2)
    assert publish(m,first,1)==one
    save(m,second,layout(pid),0); publish(m,second,1)
    assert emitted()==before+[(outlet_id(a,'L1'),1),(outlet_id(a,'L1'),2),(outlet_id(a,'L2'),1)]


def reuse_preview(m, source, target, revision, status=200):
    body = {'source_location_id': int(source.rsplit('/',1)[1]), 'source_revision': revision}
    r = m.post(target+'/reuse/preview', body)
    assert r.status_code == status, r.text
    return r.json()


def reuse_body(preview):
    return {'source_location_id': preview['source_location_id'], 'source_revision': preview['source_revision'],
            'expected_version': preview['target']['version'], 'preview_hash': preview['preview_hash']}


def test_reuse_exact_revision_is_draft_only_with_local_offers(a, app, two_outlets):
    from test_catalog_pricing import approve, propose, JAAN
    from axar_pos.models import AuthEvent, MenuPublication, Product, SaleLine, StockMovement
    m = mgr(a,MARI); src, dst = path(a), path(a,'L2')
    coffee, book = a.product_id('KOHV'), a.product_id('RAAMAT')
    doc = layout(coffee, label='Algne kohv')
    doc['placements'].append({'key':'book','group_key':'morning','product_id':book,'label':'Raamat'})
    save(m,src,doc,0); one=publish(m,src,1)
    save(m,dst,layout(coffee,label='Kohalik nupp'),0); old=publish(m,dst,1)
    pl=m.post('/api/v1/pricing/lists', {'name':'Sadam'}).json()
    assert mgr(a,JAAN).put(f"/api/v1/pricing/outlets/{outlet_id(a,'L2')}", {'price_list_id':pl['id']}).status_code==200
    assert approve(a,propose(a,coffee,290,price_list_id=pl['id'])['id']).status_code==200
    assert approve(a,propose(a,book,None,price_list_id=pl['id'])['id']).status_code==200
    a.open_drawer(); sold=a.sell([('KOHV',1)],250).json()
    receipt=a.get(f"/api/v1/sales/{sold['id']}").json()
    def counts():
        with app.state.session_factory() as s:
            return tuple(s.query(x).count() for x in (Product, SaleLine, StockMovement, MenuPublication, AuthEvent))
    before=counts()
    preview=reuse_preview(m,src,dst,1)
    assert counts()==before
    assert preview['source']['layout']==one['layout']
    assert preview['target']['layout']==old['layout']
    assert {x['product_id']:(x['status'],x['price_cents']) for x in preview['offers']}=={
        coffee:('available',290),book:('no_offer',None)}
    # Source advances after preview, but selected immutable source is exact.
    save(m,src,layout(coffee,label='Uus'),1); new=publish(m,src,2)
    before=counts()
    r=m.post(dst+'/reuse',reuse_body(preview)); assert r.status_code==200,r.text
    assert r.json()=={'version':2,'layout':one['layout']}
    assert m.get(dst).json()['published']==old
    assert m.get(src).json()['published']==new
    assert counts()==(*before[:-1],before[-1]+1)
    import json
    with app.state.session_factory() as s:
        event=s.scalar(select(AuthEvent).where(AuthEvent.event=='menu.reused'))
        detail=json.loads(event.detail)
        assert detail=={'location_id':int(dst.rsplit('/',1)[1]),'version':2,
                        'source_location_id':int(src.rsplit('/',1)[1]),'source_revision':1,
                        'preview_hash':preview['preview_hash']}
    assert m.post(dst+'/reuse',reuse_body(preview)).status_code==409  # no second save
    assert counts()==(*before[:-1],before[-1]+1)
    assert a.get(f"/api/v1/sales/{sold['id']}").json()==receipt
    assert till(a,'R3')['KOHV']['price_cents']==290
    publish(m,dst,2,422)  # missing approved local offer, never copy source price
    assert m.get(dst).json()['published']==old
    fixed=one['layout']; fixed['placements']=[p for p in fixed['placements'] if p['product_id']!=book]
    save(m,dst,fixed,2); publish(m,dst,3)
    assert till(a,'R1')['KOHV']['price_cents']==250
    assert till(a,'R3')['KOHV']['price_cents']==290


def test_reuse_refuses_stale_preview_and_parallel_confirmation(a,two_outlets):
    from test_catalog_pricing import approve, propose
    m=mgr(a,MARI); src,dst=path(a),path(a,'L2'); pid=a.product_id('KOHV')
    save(m,src,layout(pid),0); publish(m,src,1)
    p=reuse_preview(m,src,dst,1)
    assert m.post(dst+'/reuse',{**reuse_body(p),'preview_hash':'0'*64}).status_code==409
    save(m,dst,layout(pid,label='Teine juhataja'),0)
    assert m.post(dst+'/reuse',reuse_body(p)).status_code==409
    assert m.get(dst).json()['draft']['layout']['placements'][0]['label']=='Teine juhataja'
    p=reuse_preview(m,src,dst,1)
    assert approve(a,propose(a,pid,350)['id']).status_code==200
    assert m.post(dst+'/reuse',reuse_body(p)).status_code==409  # price preview is stale
    p=reuse_preview(m,src,dst,1)
    with ThreadPoolExecutor(4) as pool:
        results=list(pool.map(lambda _:m.post(dst+'/reuse',reuse_body(p)),range(4)))
    assert sorted(x.status_code for x in results)==[200,409,409,409]
    assert m.get(dst).json()['draft']['version']==2
    assert m.get(dst).json()['published'] is None
    p=m.get(f'/api/v1/catalog/products/{pid}').json()
    assert m.put(f'/api/v1/catalog/products/{pid}',{'version':p['version'],'active':False}).status_code==200
    blocked=reuse_preview(m,src,dst,1)
    assert blocked['offers'][0]['status']=='inactive'
    assert not blocked['can_apply']
    assert m.post(dst+'/reuse',reuse_body(blocked)).status_code==422
    assert m.get(dst).json()['draft']['version']==2
    reuse_preview(m,src,dst,999,404)
    reuse_preview(m,src,src,1,422)
