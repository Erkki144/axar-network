"""Independent acceptance of the actual restaurant and PEOPLE joined workflow.

Synthetic only; not a card-provider, printer, legal payroll or actual employee punch test.
"""
from test_restaurant_close_oracle import test_restaurant_close_balances_inventory_drawers_and_export as restaurant_day
from test_e2e_chain_reconciliation import day  # noqa: F401
from test_people_admin import people, P, DAY, ok, term, work, expense, result  # noqa: F401


def test_site_day_profit_reconciles_every_source_and_immutable_close(day, app, clock, people):
    owner, loc, second, _ = people
    # Existing real APIs: purchasing, recipe, production, two tills, table and kitchen,
    # cash + simulated card + matched bank transfer, refunds, inventory and count.
    restaurant_day(day, app, clock)
    assert result(owner)[loc]['operating_result_cents'] is None
    # Recorded and approved attendance, not a punch from a physical device.
    ok(term(owner, 'full-day-term1', amount=800))
    ok(work(owner, 'full-day-work1', loc, 'teenindaja', 6, 8))
    ok(expense(owner, 'full-day-rent1', loc, 'rent', 0))
    ok(expense(owner, 'full-day-other1', loc, 'other', 500))
    rent = {'pool_key':'full-day-rent','name':'Synthetic rent','category':'rent',
            'period_start':'2026-03-01','accrual_cents':31000,'payment_due_cents':93000,
            'status':'confirmed','source_ref':'SYNTHETIC-RENT:1','expected_revision':0,
            'request_key':'full-day-shared1','weights':[{'location_id':loc,'weight_bp':10000}]}
    ok(owner.post(P+'/shared-costs',rent))
    # Independent cents oracle: sales ex tax 8851 - COGS 1300 - count loss 100
    # - 2h*800*1.25 employer cost 2000 - monthly allocated rent 1000 - other 500.
    r = result(owner)[loc]
    assert (r['net_revenue_cents'], r['cogs_cents'], r['stock_loss_cents'],r['labour_cents'],r['rent_cents'],r['other_cents'],r['operating_result_cents']) == (8851,1300,100,2000,1000,500,3951)
    assert not r['pos_day_closed']
    ok(owner.post('/api/v1/admin/day-closures',{'location_id':loc,'business_date':DAY}))
    r = result(owner)[loc]
    assert r['ready_to_confirm']
    close={'request_key':'full-day-close1','location_id':loc,'business_date':DAY,'expected_revision':0,
           'expected_evidence_hash':r['review_hash'],'confirm_attendance_complete':True,'confirm_expenses_complete':True}
    approved = ok(owner.post(P+'/day-result/close',close))
    assert approved['status']=='confirmed' and approved['snapshot']['operating_result_cents']==3951
    assert ok(owner.post(P+'/day-result/close',close))['id']==approved['id']
    ok(owner.post(P+'/shared-costs',{**rent,'accrual_cents':62000,'source_ref':'SYNTHETIC-RENT:2',
                                    'expected_revision':1,'request_key':'full-day-shared2','note':'invoice correction'}))
    corrected = result(owner)[loc]
    assert corrected['operating_result_cents']==2951
    assert corrected['last_close']['snapshot']['operating_result_cents']==3951
    assert corrected['change_since_close_cents']==-1000
    assert owner.post(P+'/day-result/close',{**close,'request_key':'full-day-close2','expected_revision':1,'reason':'rent corrected'}).status_code==409
    approved2 = ok(owner.post(P+'/day-result/close',{**close,'request_key':'full-day-close3','expected_revision':1,'reason':'rent corrected','expected_evidence_hash':corrected['review_hash']}))
    assert approved2['snapshot']['operating_result_cents']==2951
