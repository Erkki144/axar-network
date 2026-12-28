"""Owner-reviewed intelligent transfer batches reuse the actual transfer ledger."""
from concurrent.futures import ThreadPoolExecutor
import json
import pytest
from sqlalchemy import select
from axar_pos.models import StockTransferBatch,StockMovement,StockBalance,AuthEvent
from test_stock_transfers import two,world,shop,settings,KG

BASE="/api/v1/admin/ai/transfers"


@pytest.fixture
def three(two,world):
    owner=two["adm"]
    third=owner.post("/api/v1/admin/locations",{"code":"TIIGER","name":"Tiiger"})
    assert third.status_code==201
    return {**two,"w3":third.json()["warehouses"][0]["id"]}


def plan(q="6",q2="2"):
    return {"legs":[{"source":"Kohviku ladu","destination":"Sadama kohvik","item":"OAD","quantity":q,"unit":"kg"},
                    {"source":"Sadama kohvik","destination":"Tiiger","item":"OAD","quantity":q2,"unit":"kg"}]}


def preview(owner,p):
    r=owner.post(BASE+"/preview",p)
    assert r.status_code==200,r.text
    return r.json()


def command(p,v,key="synthetic-batch-001"):
    return {"plan":p,"preview_hash":v["preview_hash"],"request_key":key,"confirmed":True}


def balance(world,three):
    with world.app.state.session_factory() as s:
        vals={k:s.get(StockBalance,{"item_id":three["item"],"warehouse_id":three[k]}) for k in ("w1","w2","w3")}
        return {k:(v.qty_micro,v.value_cents) if v else (0,0) for k,v in vals.items()}


def test_ordered_batch_preview_then_atomic_commit_and_replay(three,world):
    owner=three["adm"];p=plan()
    r=owner.post(BASE+"/parse-text",{"text":"Kohviku ladu -> Sadama kohvik; OAD; 6 kg\nSadama kohvik → Tiiger; OAD; 2 kg"})
    assert r.status_code==200 and r.json()["legs"]==p["legs"] and not r.json()["confirmed"]
    v=preview(owner,p)
    assert v["status"]=="review_required" and not v["posted"]
    assert [(x["source_after_micro"],x["destination_after_micro"],x["value_cents"]) for x in v["legs"]]==[(4*KG,6*KG,3000),(4*KG,2*KG,1000)]
    assert balance(world,three)=={"w1":(10*KG,5000),"w2":(0,0),"w3":(0,0)}
    body=command(p,v)
    assert owner.post(BASE+"/confirm",{**body,"confirmed":False}).status_code==409
    r=owner.post(BASE+"/confirm",body);assert r.status_code==201,r.text
    out=r.json();assert out["posted"] and len(out["legs"])==2
    assert balance(world,three)=={"w1":(4*KG,2000),"w2":(4*KG,2000),"w3":(2*KG,1000)}
    again=owner.post(BASE+"/confirm",body);assert again.status_code==200 and again.json()==out
    assert owner.post(BASE+"/confirm",{**body,"plan":plan("5")}).status_code==409
    with world.app.state.session_factory() as s:
        rows=list(s.scalars(select(StockMovement).where(StockMovement.ref_type=="transfer")))
        assert len(rows)==4 and sum(x.qty_micro for x in rows)==sum(x.value_cents for x in rows)==sum(x.cogs_cents for x in rows)==0
        assert len(list(s.scalars(select(StockTransferBatch))))==1
        assert len(list(s.scalars(select(AuthEvent).where(AuthEvent.event=="stock.transfer_batch"))))==1
    r=owner.get("/api/v1/admin/reconciliation").json()
    assert next(x for x in r["checks"] if x["check"]=="R10.stock_ledger")["status"]=="ok"


def test_preview_shortage_and_ambiguity_and_changed_stock_never_post(three,world):
    owner=three["adm"];p=plan("6","7")
    assert preview(owner,p)["preview_hash"] is None
    wrong=plan();wrong["legs"][0]["item"]="Kohv"
    v=preview(owner,wrong)
    assert v["preview_hash"] is None and v["legs"][0]["suggestions"]["item"]
    assert balance(world,three)["w1"]==(10*KG,5000)
    p=plan();v=preview(owner,p)
    r=owner.post("/api/v1/inventory/transfers",{"from_warehouse_id":three["w1"],"to_warehouse_id":three["w3"],
       "lines":[{"item_id":three["item"],"qty_micro":KG}]},{"Idempotency-Key":"changed-stock-1"})
    assert r.status_code==201,r.text
    assert owner.post(BASE+"/confirm",command(p,v)).status_code==409
    assert balance(world,three)=={"w1":(9*KG,4500),"w2":(0,0),"w3":(KG,500)}
    assert world.admin(tenant="t-b").post(BASE+"/preview",p).json()["preview_hash"] is None


def test_failure_on_second_leg_rolls_back_first(three,world,monkeypatch):
    from axar_pos import inventory,services
    owner=three["adm"];p=plan();v=preview(owner,p)
    real=inventory.stage_transfer;calls=[]
    def interrupt(*args,**kwargs):
        calls.append(kwargs["key"])
        if len(calls)==2:raise services.Conflict("synthetic interrupted batch")
        return real(*args,**kwargs)
    monkeypatch.setattr(inventory,"stage_transfer",interrupt)
    assert owner.post(BASE+"/confirm",command(p,v)).status_code==409
    assert balance(world,three)=={"w1":(10*KG,5000),"w2":(0,0),"w3":(0,0)}
    with world.app.state.session_factory() as s:
        assert not list(s.scalars(select(StockTransferBatch)))
        assert not list(s.scalars(select(StockMovement).where(StockMovement.ref_type=="transfer")))
    monkeypatch.setattr(inventory,"stage_transfer",real)
    assert owner.post(BASE+"/confirm",command(p,v)).status_code==201


def test_two_concurrent_same_key_create_one_batch(three,world):
    owner=three["adm"];p=plan();v=preview(owner,p);body=command(p,v)
    with ThreadPoolExecutor(2) as pool:
        out=list(pool.map(lambda _:owner.post(BASE+"/confirm",body),range(2)))
    assert sorted(x.status_code for x in out)==[200,201],[x.text for x in out]
    assert out[0].json()["batch_id"]==out[1].json()["batch_id"]
    assert balance(world,three)=={"w1":(4*KG,2000),"w2":(4*KG,2000),"w3":(2*KG,1000)}


def test_history_tenant_scope_and_batch_evidence_mismatch(three,world):
    owner=three["adm"];p=plan()
    r=owner.post(BASE+"/confirm",command(p,preview(owner,p)))
    assert r.status_code==201
    assert owner.get(BASE+"/history").json()["batches"]==[r.json()]
    assert world.admin(tenant="t-b").get(BASE+"/history").json()["batches"]==[]
    # A disposable synthetic database only: emulate corrupted imported evidence.
    from sqlalchemy import text
    engine=getattr(world.app.state,"admin_engine",None) or world.app.state.engine
    data=r.json();data["legs"][0]["value_cents"]+=1
    with engine.begin() as s:
        s.execute(text("UPDATE stock_transfer_batches SET evidence_json=:data WHERE id=:id"),
                  {"data":json.dumps(data),"id":data["batch_id"]})
    checks=owner.get("/api/v1/admin/reconciliation").json()["checks"]
    assert next(x for x in checks if x["check"]=="R10.stock_ledger")["status"]!="ok"


def test_postgres_transfer_evidence_append_only(three,world):
    import os
    from sqlalchemy import text
    from sqlalchemy.exc import ProgrammingError
    if not os.environ.get("AXAR_TEST_PG"):pytest.skip("PostgreSQL role")
    owner=three["adm"];p=plan();assert owner.post(BASE+"/confirm",command(p,preview(owner,p))).status_code==201
    for sql in ("UPDATE stock_transfer_batches SET evidence_json='{}'","DELETE FROM stock_transfer_batches",
                "UPDATE stock_transfer_intents SET plan_json='{}'","DELETE FROM stock_transfer_intents"):
        with world.app.state.engine.connect() as c:
            c.execute(text("SELECT set_config('app.tenant_id','t-a',true)"))
            with pytest.raises(ProgrammingError,match="permission denied"):
                c.execute(text(sql))


def test_durable_preparation_never_posts_and_restart_can_retry(three,world):
    owner=three["adm"];p=plan();body=command(p,preview(owner,p),"durable-intent-test")
    prep=owner.post(BASE+"/prepare-intent",body)
    assert prep.status_code==201 and prep.json()["status"]=="prepared",prep.text
    assert balance(world,three)=={"w1":(10*KG,5000),"w2":(0,0),"w3":(0,0)}
    assert owner.get(BASE+"/history").json()["batches"]==[]
    assert owner.post(BASE+"/prepare-intent",body).status_code==200
    assert owner.post(BASE+"/prepare-intent",{**body,"plan":plan("5")}).status_code==409
    key={"request_key":body["request_key"],"confirmed":True}
    url=BASE+"/intent?request_key="+body["request_key"]
    assert owner.get(url).json()==prep.json()
    other=world.admin(tenant="t-b")
    assert other.get(url).json()=={"status":"not_found"}
    assert other.post(BASE+"/confirm-intent",key).status_code==404
    assert owner.post(BASE+"/confirm-intent",{**key,"confirmed":False}).status_code==409
    r=owner.post(BASE+"/confirm-intent",key)
    assert r.status_code==201,r.text
    assert owner.get(url).json()=={"status":"posted","result":r.json()}
    assert owner.post(BASE+"/confirm-intent",key).json()==r.json()
    assert balance(world,three)=={"w1":(4*KG,2000),"w2":(4*KG,2000),"w3":(2*KG,1000)}


def test_prepared_intent_changed_stock_refuses_all_and_parallel_exact_retry(three,world):
    owner=three["adm"];p=plan();body=command(p,preview(owner,p),"durable-stale-intent")
    assert owner.post(BASE+"/prepare-intent",body).status_code==201
    r=owner.post("/api/v1/inventory/transfers",{"from_warehouse_id":three["w1"],"to_warehouse_id":three["w3"],
       "lines":[{"item_id":three["item"],"qty_micro":KG}]},{"Idempotency-Key":"changed-stock-2"})
    assert r.status_code==201,r.text
    assert owner.post(BASE+"/confirm-intent",{"request_key":body["request_key"],"confirmed":True}).status_code==409
    assert balance(world,three)=={"w1":(9*KG,4500),"w2":(0,0),"w3":(KG,500)}
    body=command(p,preview(owner,p),"durable-concurrent-intent");assert owner.post(BASE+"/prepare-intent",body).status_code==201
    key={"request_key":body["request_key"],"confirmed":True}
    with ThreadPoolExecutor(2) as pool:
        out=list(pool.map(lambda _:owner.post(BASE+"/confirm-intent",key),range(2)))
    assert sorted(x.status_code for x in out)==[200,201],[x.text for x in out]
    assert out[0].json()==out[1].json()
    assert balance(world,three)=={"w1":(3*KG,1500),"w2":(4*KG,2000),"w3":(3*KG,1500)}
