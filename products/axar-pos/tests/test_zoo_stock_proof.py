"""Owner's actual proposed central stock and 10 point-of-sale locations.
Synthetic quantities and cents; no new warehouse implementation.
"""
import pytest
from sqlalchemy import select
from axar_pos import worker
from axar_pos.models import Sale,StockMovement,StockBalance,AuthEvent
from test_auth import shop,world,settings,open_drawer
from test_office_places import manager_office

ONE=1_000_000


@pytest.mark.parametrize("batch",[False,True],ids=["single","ordered-batch"])
@pytest.mark.parametrize("source",["receipt","opening"])
def test_main_warehouse_ten_outlets_chain_moves_and_sells_locally(shop,world,batch,source):
    owner=shop["adm"]
    def made(r):
        assert r.status_code==201,r.text
        return r.json()
    sites={"MAIN":"Pealadu","ILLU":"Illu","TIIGER":"Tiiger","KARAKALI":"Karakali",
           "HULGE":"Hülge","BAMBI":"Bämbi","VIHM":"Vihmametsa","ELEVANT":"Elevanditorn",
           "MOMMU":"Mõmmu","BIISON":"Biison","CARTE":"Carte d’Or"}
    locations={};wh={}
    for code,name in sites.items():
        p=made(owner.post("/api/v1/admin/locations",{"code":code,"name":name}))
        locations[code]=p["id"];wh[code]=p["warehouses"][0]["id"]
    assert len(set(wh.values()))==11
    item=made(owner.post("/api/v1/inventory/items",{"sku":"COLA-SYN","name":"Coca-Cola 0,5 l","kind":"resale","uom":"pcs"}))["id"]
    if source=='opening':
        base='/api/v1/inventory/opening-stock'
        d=made(owner.post(base,{'warehouse_id':wh['MAIN'],'as_of':world.clock().isoformat(),
            'source':'Synthetic signed opening sheet','lines':[{'item_id':item,'qty_micro':48*ONE,'value_cents':3840}]},
            {'Idempotency-Key':'zoo-opening-48'}))
        assert d['status']=='draft'
        assert owner.post(base+'/'+d['id']+'/post',{'cutover_confirmed':True}).status_code==201
    else:
        sup=made(owner.post("/api/v1/inventory/suppliers",{"code":"SUP-SYN","name":"Näidistarnija"}))["id"]
        doc=made(owner.post("/api/v1/inventory/documents",{"supplier_id":sup,"warehouse_id":wh["MAIN"],"doc_type":"delivery_note",
             "doc_no":"ZOO-SYN","doc_date":"2026-03-10","lines":[{"item_id":item,"qty_micro":48*ONE,"net_cents":3840,"vat_rate_bp":2400}]}))
        assert owner.post(f"/api/v1/inventory/documents/{doc['id']}/post").status_code==200
    product=made(owner.post("/api/v1/catalog/products",{"sku":"COLA","name":"Coca-Cola 0,5 l","base_price_cents":350}))
    approver=world.staff(owner,"Synthetic approver",[("manager",None)],"5921",grant=False)
    mgr=manager_office(shop,world,approver,login="synthetic-approver")
    r=mgr.post(f"/api/v1/pricing/prices/{product['price_draft']['id']}/approve",{})
    assert r.status_code==200,r.text
    pid=product["product"]["id"]
    assert owner.post("/api/v1/inventory/sell-item",{"product_id":pid,"item_id":item}).status_code==200

    def transfer(src,dst,q,key):
        return owner.post("/api/v1/inventory/transfers",
          {"from_warehouse_id":wh[src],"to_warehouse_id":wh[dst],"lines":[{"item_id":item,"qty_micro":q*ONE}]},
          {"Idempotency-Key":key})
    if batch:
        base="/api/v1/admin/ai/transfers"
        parsed=owner.post(base+"/parse-text",{"text":"Pealadu -> Illu; Coca-Cola 0,5 l; 24 tk\nIllu -> Tiiger; Coca-Cola 0,5 l; 6 tk\nIllu -> Karakali; Coca-Cola 0,5 l; 8 tk"})
        assert parsed.status_code==200 and not parsed.json()["issues"],parsed.text
        plan={"legs":parsed.json()["legs"]}
        preview=owner.post(base+"/preview",plan).json()
        assert preview["preview_hash"] and not preview["posted"],preview
        body={"plan":plan,"preview_hash":preview["preview_hash"],"request_key":"zoo-ordered-batch","confirmed":True}
        original=owner.post(base+"/confirm",body)
        assert original.status_code==201,original.text
        replay=owner.post(base+"/confirm",body)
        assert replay.status_code==200 and replay.json()==original.json()
    else:
        assert transfer("MAIN","ILLU",24,"zoo-transfer-01").status_code==201
        assert transfer("MAIN","ILLU",24,"zoo-transfer-01").status_code==200
        assert transfer("ILLU","TIIGER",6,"zoo-transfer-02").status_code==201
        assert transfer("ILLU","KARAKALI",8,"zoo-transfer-03").status_code==201
    assert transfer("ILLU","TIIGER",11,"zoo-transfer-over").status_code==422
    def balance():
        with world.app.state.session_factory() as s:
            return {k:(r.qty_micro//ONE,r.value_cents) if r else (0,0) for k,v in wh.items()
                    for r in [s.get(StockBalance,{"item_id":item,"warehouse_id":v})]}
    assert balance()=={**{k:(0,0) for k in sites},"MAIN":(24,1920),"ILLU":(10,800),"TIIGER":(6,480),"KARAKALI":(8,640)}
    sold={}
    for n,(code,count) in enumerate([("ILLU",3),("TIIGER",2),("KARAKALI",4)]):
        reg=made(owner.post("/api/v1/admin/registers",{"location_id":locations[code],"code":code+"R1","name":code+" kassa"}))["id"]
        world.ids[("t-a",code)]=locations[code];world.ids[("t-a",code,"R1")]=reg
        pin=str(6000+n)
        staff=world.staff(owner,"Synthetic cashier "+code,[("cashier",locations[code])],pin)
        till=world.till(world.device(owner,loc=code,reg="R1"),staff,pin)
        open_drawer(till,reg)
        r=till.post("/api/v1/sales/cash",{"register_id":reg,"lines":[{"product_id":pid,"quantity":count}],"tendered_cents":count*350},{"Idempotency-Key":"zoo-sale-"+code})
        assert r.status_code==201,r.text;sold[code]=(r.json()["id"],count)
    worker.run_once(world.app.state.request_factory,world.app.state.settings,"zoo-proof")
    worker.run_once(world.app.state.request_factory,world.app.state.settings,"zoo-proof")
    assert balance()=={**{k:(0,0) for k in sites},"MAIN":(24,1920),"ILLU":(7,560),"TIIGER":(4,320),"KARAKALI":(4,320)}
    with world.app.state.session_factory() as s:
        transfers=list(s.scalars(select(StockMovement).where(StockMovement.item_id==item,StockMovement.ref_type=="transfer")))
        assert len(transfers)==6 and sum(x.qty_micro for x in transfers)==0 and sum(x.value_cents for x in transfers)==0
        assert all(x.cogs_cents==0 for x in transfers)
        for code,(sid,count) in sold.items():
            assert s.get(Sale,sid).stock_warehouse_id==wh[code]
            moves=list(s.scalars(select(StockMovement).where(StockMovement.ref_id==sid,StockMovement.item_id==item)))
            assert [(m.warehouse_id,m.qty_micro,m.cogs_cents) for m in moves]==[(wh[code],-count*ONE,count*80)]
        events=list(s.scalars(select(AuthEvent).where(AuthEvent.event==("stock.transfer_batch" if batch else "stock.transferred"))))
        assert len(events)==(1 if batch else 3)
    r=owner.get("/api/v1/inventory/reconciliation").json()
    assert r["ok"] and r["stock_value_cents"]==3120 and r["cogs_cents"]==720
