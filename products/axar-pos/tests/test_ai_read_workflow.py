"""One real restaurant chain through existing AXAR data, no hosted AI."""
import uuid
from test_inventory import inv, deliver, recipe, run_worker, GROSS_10_NET, stock_of, KG  # noqa:F401
from test_people_admin import people, term, work, expense  # noqa:F401


def key(): return str(uuid.uuid4())


def ok(r,code=200):
    assert r.status_code==code,r.text
    return r.json()


def read(owner,tool,arguments):
    return ok(owner.post("/api/v1/admin/ai/read",{"tool":tool,"arguments":arguments}))["data"]


def test_ai_local_reads_real_restaurant_stock_profit_and_staffing(a,inv,people):
    owner,loc,other,_=people
    ok(term(owner,key()),201)
    ok(work(owner,key(),loc,"teenindaja",6,8),201)
    ok(expense(owner,key(),loc,"rent",1000),201)
    ok(expense(owner,key(),loc,"other",500),201)
    deliver(inv); recipe(inv); a.open_drawer()
    assert a.sell([("SUPP",20)],20*GROSS_10_NET).status_code==201
    initial=read(owner,"site_result",{"day":"2026-03-10","location_id":loc})["rows"][0]
    assert initial["cogs_cents"] is None and initial["operating_result_cents"] is None
    run_worker(inv)
    actual=read(owner,"site_result",{"day":"2026-03-10","location_id":loc})["rows"][0]
    assert (actual["net_revenue_cents"],actual["cogs_cents"],actual["labour_cents"],actual["rent_cents"],
            actual["other_cents"],actual["operating_result_cents"])==(20000,2000,2000,1000,500,14500)
    stock=read(owner,"stock",{"warehouse_id":inv["wh"],"item_query":"Kartul"})
    assert stock["total_rows"]==1 and stock["rows"][0]["qty_micro"]==6*KG
    assert stock["rows"][0]["value_cents"]==3000
    staffing=read(owner,"staffing",{"day":"2026-03-10","location_id":loc})["rows"][0]
    assert staffing["paid_seconds"]==7200 and staffing["labour_cents"]==2000
    advice=read(owner,"order_advice",{"location_id":loc})
    assert advice["status"]=="advice_only_no_order_sent"
    assert stock_of(inv,inv["potato"])["qty_micro"]==6*KG
    assert owner.post("/api/v1/admin/ai/plan",{"question":"Kasum?"}).status_code==503
