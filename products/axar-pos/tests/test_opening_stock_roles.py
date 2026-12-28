"""A location manager prepares a first inventory; company-wide approval books value."""
from test_auth import shop, world, settings  # noqa:F401
from test_office_places import manager_office

BASE='/api/v1/inventory/opening-stock'


def test_local_manager_prepares_and_company_owner_confirms_opening(shop,world):
    owner=shop['adm'];mgr=manager_office(shop,world,shop['manager'])
    wh=owner.post('/api/v1/inventory/warehouses',{'location_id':shop['loc'],'code':'OPEN','name':'Uus ladu','is_default':True})
    assert wh.status_code==201
    item=owner.post('/api/v1/inventory/items',{'sku':'OPEN-ROLE','name':'Opening item','kind':'resale','uom':'pcs'})
    assert item.status_code==201
    body={'warehouse_id':wh.json()['id'],'as_of':world.clock().isoformat(),'source':'Synthetic signed sheet',
          'lines':[{'item_id':item.json()['id'],'qty_micro':24000000,'value_cents':1920}]}
    r=mgr.post(BASE,body,{'Idempotency-Key':'local-opening-proof'});assert r.status_code==201,r.text
    doc=r.json();assert doc['status']=='draft'
    assert mgr.post(BASE+'/'+doc['id']+'/post',{'cutover_confirmed':True}).status_code==403
    assert owner.post(BASE+'/'+doc['id']+'/post',{'cutover_confirmed':True}).status_code==201
    assert mgr.get(BASE+'/'+doc['id']).json()['status']=='posted'
