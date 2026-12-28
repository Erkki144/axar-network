"""Actual populated PostgreSQL restore, including prepared or committed intent."""
import os
import pytest
from sqlalchemy import create_engine,text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ProgrammingError
from fastapi.testclient import TestClient
from axar_pos import backup
from axar_pos.api import create_app
from axar_pos.config import Settings
from test_transfer_advice import three,two,world,shop,settings,KG,plan,preview,command,BASE
from test_backup_restore import empty_db

pytestmark=pytest.mark.skipif(not os.environ.get("AXAR_TEST_PG"),reason="PostgreSQL only")


@pytest.mark.parametrize("posted",[False,True],ids=["prepared","posted"])
def test_real_restore_preserves_transfer_intent_and_exactly_once(three,world,settings,tmp_path,empty_db,posted):
    owner=three["adm"];who=owner.get("/api/v1/auth/me").json()
    p=plan();cmd=command(p,preview(owner,p),"restore-exact-transfer")
    assert owner.post(BASE+"/prepare-intent",cmd).status_code==201
    key={"request_key":cmd["request_key"],"confirmed":True}
    if posted:
        r=owner.post(BASE+"/confirm-intent",key);assert r.status_code==201,r.text
        original=r.json()
    dump=tmp_path/"transfer.dump";manifest=backup.dump(settings.admin_database_url,dump)
    assert manifest["tables"]["stock_transfer_intents"]["rows"]==1
    assert manifest["tables"]["stock_transfer_batches"]["rows"]==int(posted)
    backup.restore(empty_db,dump)
    assert backup.verify(empty_db,dump)==[]
    app_url=make_url(settings.database_url).set(database=make_url(empty_db).database).render_as_string(hide_password=False)
    engine=create_engine(app_url)
    try:
        with engine.connect() as c:
            assert c.scalar(text("SELECT count(*) FROM stock_transfer_intents"))==0
            c.execute(text("SELECT set_config('app.tenant_id','t-a',true)"))
            assert c.scalar(text("SELECT count(*) FROM stock_transfer_intents"))==1
        with engine.connect() as c:
            c.execute(text("SELECT set_config('app.tenant_id','t-a',true)"))
            with pytest.raises(ProgrammingError,match="permission denied"):
                c.execute(text("DELETE FROM stock_transfer_intents"))
    finally:engine.dispose()
    restored=create_app(Settings(database_url=app_url,admin_database_url=empty_db,demo_identity=True,clock=settings.clock))
    try:
        with TestClient(restored) as c:
            h={"X-Tenant-ID":"t-a","X-Cashier-ID":who["staff_id"],"X-Role":"owner"}
            url=BASE+"/intent?request_key="+key["request_key"]
            assert c.get(url,headers={**h,"X-Cashier-ID":"restored-other-owner"}).json()=={"status":"not_found"}
            assert c.get(url,headers={**h,"X-Tenant-ID":"t-b"}).json()=={"status":"not_found"}
            status=c.get(url,headers=h).json();assert status["status"]==("posted" if posted else "prepared"), status
            r=c.post(BASE+"/confirm-intent",headers=h,json=key);assert r.status_code==(200 if posted else 201),r.text
            result=r.json()
            if posted:assert result==original
            assert c.post(BASE+"/confirm-intent",headers=h,json=key).json()==result
            assert c.get(url,headers=h).json()=={"status":"posted","result":result}
            stock=c.get("/api/v1/inventory/stock",headers=h).json()
            qty={x["warehouse_id"]:(x["qty_micro"],x["value_cents"]) for x in stock if x["item_id"]==three["item"]}
            assert qty=={three["w1"]:(4*KG,2000),three["w2"]:(4*KG,2000),three["w3"]:(2*KG,1000)}
    finally:restored.state.engine.dispose();restored.state.admin_engine.dispose()
