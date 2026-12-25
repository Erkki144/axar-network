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
