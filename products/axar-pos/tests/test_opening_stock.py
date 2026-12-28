"""Opening balances are a distinct, exact, audited inventory event."""
from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select
from axar_pos.models import StockMovement, StockOpeningIntent, StockOpeningDecision
from test_inventory import inv, deliver, recipe, stock_of, run_worker, recon, KG

BASE='/api/v1/inventory/opening-stock'


def paper(inv, clock, **kwargs):
    body={'warehouse_id':inv['wh'],'as_of':clock().isoformat(),'source':'Signed synthetic carry-over sheet',
          'lines':[{'item_id':inv['potato'],'qty_micro':48*KG,'value_cents':3840}]}
    body.update(kwargs);return body


def prepare(inv,body,key='opening-12345'):
    return inv['m'].post(BASE,body,{'Idempotency-Key':key})


def post(inv,id,confirm=True):
    return inv['m'].post(f'{BASE}/{id}/post',{'cutover_confirmed':confirm})


def test_opening_draft_cost_posting_sale_and_audit(inv,a,clock):
    body=paper(inv,clock)
    res=prepare(inv,body);assert res.status_code==201,res.text
    draft=res.json();assert draft['status']=='draft' and draft['total_cents']==3840
    assert inv['m'].get('/api/v1/inventory/stock').json()==[]
    assert prepare(inv,body).status_code==200
    assert prepare(inv,{**body,'source':'another report'}).status_code==409
    assert post(inv,draft['id'],False).status_code==422
    r=post(inv,draft['id']);assert r.status_code==201,r.text
    result=r.json();assert result['status']=='posted' and result['accounting_status']=='opening_entry_pending'
    assert result['accounting_proposal']=={'inventory_debit_cents':3840,'opening_clearing_credit_cents':3840}
    assert post(inv,draft['id']).status_code==200
    assert inv['m'].post(f"{BASE}/{draft['id']}/cancel").status_code==409
    assert prepare(inv,body,'another-opening').status_code==409
    assert stock_of(inv,inv['potato'])['value_cents']==3840
    assert inv['m'].get('/api/v1/inventory/documents').json()==[]
    recipe(inv,per_portion=KG);a.open_drawer();r=a.sell([('SUPP',9)],20000);assert r.status_code==201,r.text
    run_worker(inv)
    b=stock_of(inv,inv['potato']);assert (b['qty_micro'],b['value_cents'])==(39*KG,3120)
    proof=recon(inv);assert proof['stock_value_cents']==3120 and proof['cogs_cents']==720
    with inv['app'].state.session_factory() as s:
        m=list(s.scalars(select(StockMovement).where(StockMovement.ref_type=='stock_opening')))
        assert [(x.qty_micro,x.value_cents,x.cogs_cents,x.kind) for x in m]==[(48*KG,3840,0,'opening_balance')]


def test_opening_explicit_value_and_cancel_no_effect(inv,clock):
    body=paper(inv,clock,lines=[{'item_id':inv['potato'],'qty_micro':KG,'value_cents':0}])
    assert prepare(inv,body).status_code==422
    body['lines'][0]['confirm_zero_value']=True
    res=prepare(inv,body);assert res.status_code==201,res.text
    cid=res.json()['id'];assert inv['m'].post(f'{BASE}/{cid}/cancel').status_code==201
    assert inv['m'].post(f'{BASE}/{cid}/cancel').status_code==200
    assert post(inv,cid).status_code==409
    assert inv['m'].get('/api/v1/inventory/stock').json()==[]
    r=prepare(inv,body,'new-opening');assert r.status_code==201
    assert post(inv,r.json()['id']).status_code==201
    assert stock_of(inv,inv['potato'])['value_cents']==0


def test_prepared_opening_refuses_after_regular_receipt(inv,clock):
    r=prepare(inv,paper(inv,clock));assert r.status_code==201,r.text
    deliver(inv,qty=2*KG,net=500)
    assert post(inv,r.json()['id']).status_code==409
    assert stock_of(inv,inv['potato'])['value_cents']==500
    assert recon(inv)['stock_value_cents']==500


def test_parallel_opening_confirmations_conserve_value(inv,clock):
    body=paper(inv,clock)
    one=prepare(inv,body,'opening-one').json()['id']
    two=prepare(inv,body,'opening-two').json()['id']
    with ThreadPoolExecutor(2) as ex:
        results=list(ex.map(lambda id:post(inv,id).status_code,[one,two]))
    assert sorted(results)==[201,409]
    assert recon(inv)['stock_value_cents']==3840


def test_opening_migration_keeps_evidence_and_refuses_unsafe_rollback(inv,clock,database_urls):
    if not database_urls[1]:pytest.skip('real PostgreSQL schema migration')
    from test_migration_late_cost_shares import _migrate
    body=paper(inv,clock)
    opening=prepare(inv,body);assert opening.status_code==201
    assert post(inv,opening.json()['id']).status_code==201
    with pytest.raises(RuntimeError,match='Opening stock evidence exists'):
        _migrate(database_urls[1],'0086',down=True)
    assert recon(inv)['stock_value_cents']==3840
    assert inv['m'].get(BASE+'/'+opening.json()['id']).json()['status']=='posted'


def test_normal_count_after_opening_keeps_opening_history_and_values_difference(inv,clock):
    from test_stocktake import new_count, enter, post as post_count
    opened=prepare(inv,paper(inv,clock)).json()['id']
    assert post(inv,opened).status_code==201
    clock.at += timedelta(minutes=5)
    cid=new_count(inv).json()['id']
    assert enter(inv,cid,[(inv['potato'],47*KG,False)]).status_code==200
    r=post_count(inv,cid);assert r.status_code==200,r.text
    assert r.json()['summary']['loss_cents']==80
    b=stock_of(inv,inv['potato']);assert (b['qty_micro'],b['value_cents'])==(47*KG,3760)
    assert post(inv,opened).status_code==200
    assert recon(inv)['stock_value_cents']==3760
    assert inv['m'].get(BASE+'/'+opened).json()['total_cents']==3840


def test_parallel_disjoint_opening_documents_have_one_warehouse_decision(inv,clock):
    other=inv['m'].post('/api/v1/inventory/items',{'sku':'OPEN-SECOND','name':'Other goods','kind':'resale','uom':'pcs'})
    assert other.status_code==201
    one=prepare(inv,paper(inv,clock),'opening-disjoint-1').json()['id']
    two=prepare(inv,paper(inv,clock,lines=[{'item_id':other.json()['id'],'qty_micro':24*KG,'value_cents':1920}]),'opening-disjoint-2').json()['id']
    with ThreadPoolExecutor(2) as ex: results=list(ex.map(lambda id:post(inv,id).status_code,[one,two]))
    assert sorted(results)==[201,409]
    assert recon(inv)['stock_value_cents'] in (3840,1920)


def test_late_pre_cutover_sale_is_visible_for_review_not_silently_green(inv,a,clock):
    original_clock=clock.at
    clock.at=original_clock-timedelta(minutes=5)
    recipe(inv,per_portion=KG)
    clock.at=original_clock
    opening=prepare(inv,paper(inv,clock)).json()['id'];assert post(inv,opening).status_code==201
    # Synthetic historical business timestamp, modeling a late recorded sale.
    # The sale is retained and its stock effect is not hidden.
    clock.at=original_clock-timedelta(minutes=2)
    a.open_drawer();r=a.sell([('SUPP',1)],2000);assert r.status_code==201,r.text
    clock.at=original_clock+timedelta(minutes=1)
    run_worker(inv)
    r=inv['m'].get('/api/v1/inventory/reconciliation').json()
    assert not r['ok'] and {'opening_stock':opening,'reason':'sale_precedes_opening_cutover'} in r['mismatches']
    assert r['stock_value_cents']==3760 and r['cogs_cents']==80
