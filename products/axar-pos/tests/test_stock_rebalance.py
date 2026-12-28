from sqlalchemy import select
from axar_pos.models import StockBalance,StockTransferBatch
from test_transfer_advice import three,two,world,shop,settings,KG


def test_rebalance_before_purchase_protects_reserve_and_recomputes(three,world):
    owner=three["adm"];item=three["item"]
    def level(wh,minimum,target):
        r=owner.put("/api/v1/inventory/levels",{"warehouse_id":wh,"lines":[{"item_id":item,"min_qty_micro":minimum*KG,
                "target_qty_micro":target*KG,"was_min":None,"was_target":None}]})
        assert r.status_code==200,r.text
    # Source 10kg, protect 4kg. Two recipients each have 0kg, minimum 3,
    # target 5. All six surplus kg must satisfy both minimums, not one target.
    level(three["w1"],2,4);level(three["w2"],3,5);level(three["w3"],3,5)
    body={"tool":"order_advice","arguments":{"location_id":None}}
    advice=owner.post("/api/v1/admin/ai/read",body)
    assert advice.status_code==200,advice.text
    data=advice.json()["data"];reb=data["internal_transfer"]
    assert sum(x["qty_micro"] for x in reb["legs"])==6*KG
    assert {x["destination_id"]:x["qty_micro"] for x in reb["legs"]}=={three["w2"]:3*KG,three["w3"]:3*KG}
    assert all(x["source_reserve_micro"]==4*KG for x in reb["legs"])
    assert {x["warehouse_id"]:x["remaining_need_micro"] for x in reb["remaining"]}=={three["w2"]:2*KG,three["w3"]:2*KG}
    assert all(x["order_qty_micro"]==5*KG for x in data["rows"])
    with world.app.state.session_factory() as s:
        assert not list(s.scalars(select(StockTransferBatch)))
        assert s.get(StockBalance,{"item_id":item,"warehouse_id":three["w1"]}).qty_micro==10*KG
    base="/api/v1/admin/ai/transfers"
    plan={"protect_reserve":True,"legs":[{"source":x["source_code"],"destination":x["destination_code"],"item":x["sku"],"quantity":"3","unit":"kg"} for x in reb["legs"]]}
    preview=owner.post(base+"/preview",plan).json();assert preview["preview_hash"],preview
    cmd={"plan":plan,"preview_hash":preview["preview_hash"],"request_key":"rebalance-test-01","confirmed":True}
    assert owner.post(base+"/prepare-intent",cmd).status_code==201
    assert owner.post(base+"/confirm-intent",{"request_key":cmd["request_key"],"confirmed":True}).status_code==201
    # Both locations now meet minimum; old recommendations are not silently
    # kept alive to create unnecessary orders.
    next_data=owner.post("/api/v1/admin/ai/read",body).json()["data"]
    assert next_data["rows"]==[] and next_data["internal_transfer"]["legs"]==[]
    with world.app.state.session_factory() as s:
        assert s.get(StockBalance,{"item_id":item,"warehouse_id":three["w1"]}).qty_micro==4*KG


def test_rebalance_never_uses_unconfigured_source(three,world):
    owner=three["adm"]
    assert owner.put("/api/v1/inventory/levels",{"warehouse_id":three["w2"],"lines":[{"item_id":three["item"],"min_qty_micro":2*KG,
           "target_qty_micro":4*KG,"was_min":None,"was_target":None}]}).status_code==200
    data=owner.post("/api/v1/admin/ai/read",{"tool":"order_advice","arguments":{"location_id":None}}).json()["data"]
    assert data["internal_transfer"]["legs"]==[]
    assert data["internal_transfer"]["remaining"][0]["remaining_need_micro"]==4*KG


def test_rebalance_protected_reserve_rechecked_after_review(three,world):
    owner=three["adm"];item=three["item"];base="/api/v1/admin/ai/transfers"
    def level(wh,minimum,target,previous=(None,None)):
        r=owner.put("/api/v1/inventory/levels",{"warehouse_id":wh,"lines":[{"item_id":item,"min_qty_micro":minimum*KG,
                "target_qty_micro":target*KG,"was_min":previous[0],"was_target":previous[1]}]})
        assert r.status_code==200,r.text
    plan={"protect_reserve":True,"legs":[{"source":"Kohviku ladu","destination":"Sadama kohvik","item":"OAD","quantity":"6","unit":"kg"}]}
    level(three["w2"],2,6)
    assert owner.post(base+"/preview",plan).json()["issues"]==["1:reserve_unconfigured"]
    level(three["w1"],2,4)
    v=owner.post(base+"/preview",plan).json();assert v["preview_hash"] and v["legs"][0]["protected_reserve_micro"]==4*KG
    body={"plan":plan,"preview_hash":v["preview_hash"],"request_key":"reserve-changed-test","confirmed":True}
    assert owner.post(base+"/prepare-intent",body).status_code==201
    level(three["w1"],2,5,(2*KG,4*KG))
    assert owner.post(base+"/confirm-intent",{"request_key":body["request_key"],"confirmed":True}).status_code==409
    assert owner.post(base+"/preview",plan).json()["issues"]==["1:reserve_violation"]
    with world.app.state.session_factory() as s:
        assert s.get(StockBalance,{"item_id":item,"warehouse_id":three["w1"]}).qty_micro==10*KG
        assert list(s.scalars(select(StockTransferBatch)))==[]


def test_rebalance_incoming_reduces_recipient_need_but_is_never_donor(three,world):
    owner=three["adm"];item=three["item"]
    def level(wh,minimum,target):
        r=owner.put("/api/v1/inventory/levels",{"warehouse_id":wh,"lines":[{"item_id":item,"min_qty_micro":minimum*KG,
            "target_qty_micro":target*KG,"was_min":None,"was_target":None}]})
        assert r.status_code==200,r.text
    supplier=owner.get("/api/v1/inventory/suppliers").json()[0]["id"]
    def order(wh,q):
        r=owner.post("/api/v1/inventory/orders",{"supplier_id":supplier,"warehouse_id":wh,"lines":[{"item_id":item,"qty_micro":q*KG,"was_on_way_micro":0}]})
        assert r.status_code==201,r.text
    level(three["w1"],2,8);level(three["w2"],3,5);level(three["w3"],2,4)
    order(three["w2"],2);order(three["w3"],50)
    data=owner.post("/api/v1/admin/ai/read",{"tool":"order_advice","arguments":{"location_id":None}}).json()["data"]
    r=data["internal_transfer"];assert len(r["legs"])==1
    leg=r["legs"][0];assert (leg["source_id"],leg["destination_id"],leg["qty_micro"])==(three["w1"],three["w2"],2*KG)
    assert r["remaining"][0]["remaining_need_micro"]==KG



def test_rebalance_recipient_purchase_after_review_holds_transfer(three,world):
    owner=three["adm"];item=three["item"];base="/api/v1/admin/ai/transfers"
    for wh,low,target in [(three["w1"],2,4),(three["w2"],3,5)]:
        assert owner.put("/api/v1/inventory/levels",{"warehouse_id":wh,"lines":[{"item_id":item,"min_qty_micro":low*KG,
                  "target_qty_micro":target*KG,"was_min":None,"was_target":None}]}).status_code==200
    plan={"protect_reserve":True,"legs":[{"source":"Kohviku ladu","destination":"Sadama kohvik","item":"OAD","quantity":"5","unit":"kg"}]}
    v=owner.post(base+"/preview",plan).json();assert v["preview_hash"],v
    body={"plan":plan,"preview_hash":v["preview_hash"],"request_key":"recipient-order-after-review","confirmed":True}
    assert owner.post(base+"/prepare-intent",body).status_code==201
    supplier=owner.get("/api/v1/inventory/suppliers").json()[0]["id"]
    r=owner.post("/api/v1/inventory/orders",{"supplier_id":supplier,"warehouse_id":three["w2"],"lines":[{"item_id":item,"qty_micro":2*KG,"was_on_way_micro":0}]})
    assert r.status_code==201,r.text
    assert owner.post(base+"/confirm-intent",{"request_key":body["request_key"],"confirmed":True}).status_code==409
    assert owner.post(base+"/preview",plan).json()["issues"]==["1:target_violation"]
    with world.app.state.session_factory() as s:
        assert s.get(StockBalance,{"item_id":item,"warehouse_id":three["w1"]}).qty_micro==10*KG
        assert list(s.scalars(select(StockTransferBatch)))==[]
