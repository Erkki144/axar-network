"""Published menu and Office draft are different realms and location scopes."""
from sqlalchemy import select
from test_auth import settings, world, shop, MGR_PW  # noqa: F401
from test_menu_studio import layout
from axar_pos.models import Product


def test_menu_realm_and_location_boundaries(shop,world):
    office=shop['adm']; till=shop['till']; loc=shop['loc']; loc2=world.ids[('t-a','L2')]; other=world.ids[('t-b','L1')]
    path=f'/api/v1/catalog/menu/{loc}'
    with world.app.state.session_factory() as s:
        pid=s.scalar(select(Product.id).where(Product.tenant_id=='t-a'))
    body={'expected_version':0,'layout':layout(pid)}
    assert till.put(path,body).status_code==403
    assert till.get(path).status_code==403
    assert office.get('/api/v1/menu').status_code==403
    assert office.get(f'/api/v1/catalog/menu/{other}').status_code==404
    secret=office.put(f"/api/v1/admin/staff/{shop['manager']}/credentials",{'login':'mart','password':MGR_PW}).json()['totp_secret']
    scoped=world.admin(login='mart',password=MGR_PW,secret=secret)
    assert scoped.get(f'/api/v1/catalog/menu/{loc2}').status_code==403
    assert scoped.put(f'/api/v1/catalog/menu/{loc2}',body).status_code==403
    assert scoped.put(path,body).status_code==200
    assert scoped.post(path+'/publish',{'version':1}).status_code==200
    assert office.put(f'/api/v1/catalog/menu/{loc2}',{'expected_version':0,'layout':layout(pid,label='Teine koht')}).status_code==200
    assert office.post(f'/api/v1/catalog/menu/{loc2}/publish',{'version':1}).status_code==200
    # Supplying another register cannot change this device's outlet.
    reg2=world.ids[('t-a','L2','R1')]
    actual=till.get(f'/api/v1/menu?register_id={reg2}').json()['published']
    assert actual['layout']['placements'][0]['label']=='Kohv'


def test_product_menu_usage_scope_and_realm(shop, world):
    office=shop['adm']; till=shop['till']; loc=shop['loc']; loc2=world.ids[('t-a','L2')]
    with world.app.state.session_factory() as s:
        pid=s.scalar(select(Product.id).where(Product.tenant_id=='t-a'))
        foreign=s.scalar(select(Product.id).where(Product.tenant_id=='t-b'))
    for place, label in ((loc,'Nähtav nupp'),(loc2,'Piiratud nupp')):
        path=f'/api/v1/catalog/menu/{place}'
        assert office.put(path,{'expected_version':0,'layout':layout(pid,label=label)}).status_code==200
        assert office.post(path+'/publish',{'version':1}).status_code==200
    endpoint=f'/api/v1/catalog/products/{pid}/menu-placements'
    assert till.get(endpoint).status_code==403
    assert office.get(f'/api/v1/catalog/products/{foreign}/menu-placements').status_code==404
    assert {x['location_id'] for x in office.get(endpoint).json()['locations']}=={loc,loc2}
    secret=office.put(f"/api/v1/admin/staff/{shop['manager']}/credentials",{'login':'mart','password':MGR_PW}).json()['totp_secret']
    scoped=world.admin(login='mart',password=MGR_PW,secret=secret)
    result=scoped.get(endpoint)
    assert result.status_code==200, result.text
    assert [x['location_id'] for x in result.json()['locations']]==[loc]
    assert 'Piiratud nupp' not in result.text
    assert scoped.get(f'/api/v1/catalog/products/{foreign}/menu-placements').status_code==404


def test_layout_only_response_is_bound_to_device_not_requested_register(shop,world):
    office=shop['adm']; till=shop['till']; loc=shop['loc']; loc2=world.ids[('t-a','L2')]
    with world.app.state.session_factory() as s:
        pid=s.scalar(select(Product.id).where(Product.tenant_id=='t-a'))
    for place, label in ((loc,'Oma'),(loc2,'Võõras')):
        path=f'/api/v1/catalog/menu/{place}'
        assert office.put(path,{'expected_version':0,'layout':layout(pid,label=label)}).status_code==200
        assert office.post(path+'/publish',{'version':1}).status_code==200
    requested=world.ids[('t-a','L2','R1')]
    url=f'/api/v1/menu?register_id={requested}&layout_only=true'
    assert office.get(url).status_code==403
    r=till.get(url); assert r.status_code==200
    assert set(r.json())=={'location_id','published'}
    assert r.json()['location_id']==loc
    assert r.json()['published']['layout']['placements'][0]['label']=='Oma'
    assert 'Võõras' not in r.text


def test_reuse_requires_scope_at_both_locations(shop,world):
    office=shop['adm']; till=shop['till']; loc=shop['loc']; loc2=world.ids[('t-a','L2')]; other=world.ids[('t-b','L1')]
    with world.app.state.session_factory() as s:
        pid=s.scalar(select(Product.id).where(Product.tenant_id=='t-a'))
    def path(place): return f'/api/v1/catalog/menu/{place}'
    for place in (loc,loc2):
        assert office.put(path(place),{'expected_version':0,'layout':layout(pid,label=str(place))}).status_code==200
        assert office.post(path(place)+'/publish',{'version':1}).status_code==200
    def body(source): return {'source_location_id':source,'source_revision':1}
    p=office.post(path(loc2)+'/reuse/preview',body(loc))
    assert p.status_code==200,p.text
    confirm={**body(loc),'expected_version':p.json()['target']['version'],'preview_hash':p.json()['preview_hash']}
    assert till.post(path(loc2)+'/reuse/preview',body(loc)).status_code==403
    assert till.post(path(loc2)+'/reuse',confirm).status_code==403
    assert office.post(path(other)+'/reuse/preview',body(loc)).status_code==404
    assert office.post(path(loc)+'/reuse/preview',body(other)).status_code==404
    secret=office.put(f"/api/v1/admin/staff/{shop['manager']}/credentials",{'login':'mart','password':MGR_PW}).json()['totp_secret']
    scoped=world.admin(login='mart',password=MGR_PW,secret=secret)
    assert scoped.post(path(loc2)+'/reuse/preview',body(loc)).status_code==403
    assert scoped.post(path(loc)+'/reuse/preview',body(loc2)).status_code==403
    assert scoped.post(path(loc2)+'/reuse',confirm).status_code==403
    assert scoped.post(path(loc)+'/reuse',{**confirm,'source_location_id':loc2}).status_code==403
    assert office.get(path(loc2)).json()['draft']['version']==1


def test_linked_basis_is_not_disclosed_to_manager_without_source_scope(shop,world):
    office=shop['adm']; loc=shop['loc']; loc2=world.ids[('t-a','L2')]
    with world.app.state.session_factory() as s:
        pid=s.scalar(select(Product.id).where(Product.tenant_id=='t-a'))
    src=f'/api/v1/catalog/menu/{loc2}'; dst=f'/api/v1/catalog/menu/{loc}'
    assert office.put(src,{'expected_version':0,'layout':layout(pid,label='Allikas')}).status_code==200
    assert office.post(src+'/publish',{'version':1}).status_code==200
    body={'source_location_id':loc2,'source_revision':1,'mode':'link'}
    p=office.post(dst+'/reuse/preview',body);assert p.status_code==200,p.text
    assert office.post(dst+'/reuse',{**body,'expected_version':0,'preview_hash':p.json()['preview_hash']}).status_code==200
    assert office.get(dst).json()['basis']=={'location_id':loc2,'revision':1}
    secret=office.put(f"/api/v1/admin/staff/{shop['manager']}/credentials",{'login':'mart','password':MGR_PW}).json()['totp_secret']
    scoped=world.admin(login='mart',password=MGR_PW,secret=secret)
    assert scoped.get(dst).json()['basis'] is None
    assert scoped.post(dst+'/reuse/preview',{**body,'mode':'rebase'}).status_code==403
    assert scoped.put(dst,{'expected_version':1,'layout':layout(pid,label='Kohalik')}).status_code==200
    assert office.get(dst).json()['basis']=={'location_id':loc2,'revision':1}
