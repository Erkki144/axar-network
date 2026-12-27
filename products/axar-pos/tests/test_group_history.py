"""Reporting group evidence must follow the actual completed receipt, not today's tree."""
import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select
from test_auth import open_drawer, settings, shop, world  # noqa:F401
from test_drawer_sync import deliver, forge, waiting  # noqa:F401
from test_edge_catalog import kati, news, office, coffee  # noqa:F401
from test_edge_setup import central, make_till, till  # noqa:F401
from test_till_bills import by_card
from axar_pos import journal
from axar_pos.models import Product, ProductGroup, Sale, SaleLine, SyncOutbox


def set_group(shop, label):
    with office(shop) as s:
        group=ProductGroup(tenant_id="t-a",name=label)
        s.add(group); s.flush()
        coffee(s).group_id=group.id
        return group.id


@pytest.mark.parametrize("kind", ["cash","bill"])
def test_offline_group_snapshot_is_preserved_when_centre_already_regrouped(shop,till,kati,news,kind):
    old=set_group(shop,"Vana rühm")
    assert news.round()>0
    till.up=False
    if kind=="cash":
        assert kati.sell(shop["reg"],qty=2).status_code==201
    else:
        by_card(kati,till)
    [local]=till.rows(SaleLine)
    assert json.loads(local.reporting_group_path)==[[old,"Vana rühm"]]
    assert local.reporting_group_source=="receipt"
    new=set_group(shop,"Uus rühm")
    with office(shop) as s:
        s.get(ProductGroup,old).name="Muudetud vana"
    till.start()
    till.up=True
    # New catalogue arrives before old sale sync; original snapshot still travels.
    from axar_pos import edge_catalog
    assert edge_catalog.Refresher(till.app.state.request_factory,till.settings).round()>0
    for _ in range(3):
        deliver(till)
    [there]=central(shop,SaleLine)
    assert (there.reporting_group_path,there.reporting_group_source)==(local.reporting_group_path,"device")
    assert there.gross_cents==500
    assert waiting(shop)==[]
    rep=shop["adm"].get("/api/v1/admin/sales-report").json()
    assert [(r["path"],r["net_cents"]) for r in rep["by_group"]]==[([[old,"Vana rühm"]],500)]
    assert len(central(shop,Sale))==1 and new!=old
    if kind=="cash":
        from test_till_refund_stock import refund
        from test_edge_login import KATI, MART
        till.unlock(MART)
        k=till.unlock(KATI)
        till.up=False
        refund(k,till,till.rows(Sale)[0].id,"historical-group-refund")
        till.up=True
        deliver(till);deliver(till)
        assert waiting(shop)==[]
        rep=shop["adm"].get("/api/v1/admin/sales-report").json()
        assert [(r["path"],r["sales_cents"],r["refunds_cents"],r["net_cents"]) for r in rep["by_group"]]==[
            ([[old,"Vana rühm"]],500,250,250)]


def test_legacy_and_invalid_device_group_claims_are_unknown_not_missing_money(shop,forge):
    old=set_group(shop,"Praegune rühm")
    with office(shop) as s:
        foreign=ProductGroup(tenant_id="t-b",name="Foreign group")
        s.add(foreign);s.flush(); foreign_id=foreign.id
    assert forge("drawer_open",opening_float_cents=1000)[0]=="accepted"
    base={"lines":[["KOHV",1]],"tendered_cents":250,"expect":{"total_cents":250,"cash_due_cents":250}}
    for claim in ({}, {"reporting_group_paths":{"paths":[[[foreign_id,"Foreign group"]]],"lines":[0]}},
                  {"reporting_group_paths":{"paths":[[[old,"Praegune rühm"]]],"lines":[True]}},
                  {"reporting_group_paths":{"paths":[[[old,"A"],[old,"B"]]],"lines":[0]}},
                  {"reporting_group_paths":{"paths":[[]],"lines":[0]}}):
        assert forge("sale",**base,**claim)[0]=="accepted"
    rep=shop["adm"].get("/api/v1/admin/sales-report").json()
    assert {r["name"]:r["net_cents"] for r in rep["by_group"]}=={
        "Rühm teadmata (ajalooline viide puudub)":1000,"Rühmata":250}
    rows=central(shop,SaleLine)
    assert sum(r.reporting_group_path is None for r in rows)==4
    assert sum(r.gross_cents for r in rows)==1250


@pytest.fixture(autouse=True)
def small_entries(monkeypatch):
    """A till's entry may be 150 000 characters long; the way past the limit is tried with a smaller one."""
    monkeypatch.setattr(journal,"MAX_SYNC_PAYLOAD",20_000)


def oversized_receipt(shop,till,kati,news):
    ids=[]
    with office(shop) as s:
        extra=Product(tenant_id="t-a",sku="LARGE",name="Lisatoode",price_cents=250)
        s.add(extra);s.flush()
        for p in (coffee(s),extra):
            parent=None
            for i in range(64):
                g=ProductGroup(tenant_id="t-a",parent_id=parent,name=chr(92)*99+str(i%10))
                s.add(g);s.flush();parent=g.id
            p.group_id=parent
            ids.append(p.id)
    assert news.round()>0
    till.up=False
    r=kati.post("/api/v1/sales/cash",{"register_id":shop["reg"],"tendered_cents":500,
               "lines":[{"product_id":pid,"quantity":1} for pid in ids]}, {"Idempotency-Key":str(uuid.uuid4())})
    assert r.status_code==201,r.text
    rows=till.rows(SaleLine)
    assert all(len(json.loads(x.reporting_group_path))==64 for x in rows)
    payload=next(e.payload for e in till.rows(SyncOutbox) if e.entry_type=="sale")
    assert len(payload)<=journal.MAX_SYNC_PAYLOAD
    assert "reporting_group_paths" not in json.loads(payload)
    till.up=True
    deliver(till)
    assert waiting(shop)==[]
    assert all(x.reporting_group_path is None for x in central(shop,SaleLine))
    assert sum(x.gross_cents for x in central(shop,SaleLine))==500
    return rows


def test_group_metadata_never_strands_an_otherwise_sendable_large_receipt(shop,till,kati,news):
    oversized_receipt(shop,till,kati,news)


def test_legacy_group_upgrade_preserves_existing_receipt_and_journal(shop,forge,database_urls):
    from test_offline_authority import _migrate
    from sqlalchemy import text
    assert forge("drawer_open",opening_float_cents=1000)[0]=="accepted"
    assert forge("sale",lines=[["KOHV",1]],tendered_cents=250,
                 expect={"total_cents":250,"cash_due_cents":250})[0]=="accepted"
    def snapshot():
        with office(shop) as s:
            # Select only columns present at 0057; no historic rows are changed.
            return list(s.execute(text("SELECT id, sale_id, product_id, sku, quantity, gross_cents, vat_cents "
                                       "FROM sale_lines WHERE tenant_id='t-a' ORDER BY id")))
    def verified():
        with office(shop) as s:
            return journal.verify(s,"t-a",journal.stream_for_register(shop["reg"]))
    before=snapshot()
    proof=verified()
    assert proof["ok"]
    engine=shop["w"].app.state.admin_engine
    if engine.dialect.name=="postgresql":
        assert _migrate(database_urls[1],"0057",down=True)[0]=="0057"
        assert snapshot()==before
        assert _migrate(database_urls[1],"head")[0]=="0060"
    else:
        # A disposable pre-upgrade SQLite schema; the legacy receipt already
        # had NULL values, so no evidence is lost by removing the new columns.
        from axar_pos.db import migrate
        with engine.begin() as c:
            c.exec_driver_sql("ALTER TABLE sale_lines DROP COLUMN reporting_group_source")
            c.exec_driver_sql("ALTER TABLE sale_lines DROP COLUMN reporting_group_path")
        assert snapshot()==before
        migrate(engine);migrate(engine)
    assert snapshot()==before and verified()==proof
    [line]=central(shop,SaleLine)
    assert line.reporting_group_path is None and line.reporting_group_source is None


def test_oversized_group_proof_reconstructs_original_hash_not_current_tree(shop,till,kati,news):
    from copy import deepcopy
    from axar_pos import group_proof
    from axar_pos.models import DeviceInbox
    local = oversized_receipt(shop,till,kati,news)
    device_id = till.settings.edge_device_id
    entry_id = next(x.entry_id for x in till.rows(SyncOutbox) if x.entry_type == "sale")
    with till.f() as s:
        proof = group_proof.prepare(s, "t-a", device_id, entry_id)
    assert proof is not None
    # The mutable current tree is no longer the same as the actual receipt.
    set_group(shop,"New group after old sale")
    with office(shop) as s:
        for path in (json.loads(ln.reporting_group_path) for ln in local):
            s.get(ProductGroup,path[0][0]).name = "Renamed after receipt"
    with office(shop) as s:
        inbox,sale,paths = group_proof.verify(s,"t-a",device_id,proof)
        assert inbox.entry_id == entry_id and inbox.sale_id == sale.id
        assert sale.total_cents == 500
        assert [p for _,p in paths] == [ln.reporting_group_path for ln in local]
        assert [line.id for line in sale.lines] == [line_id for line_id,_ in paths]
        assert all(ln.reporting_group_path is None for ln in sale.lines)
    # Both altered metadata and an altered wire that recalculates its own
    # hash are rejected by the original accepted central inbox commitment.
    for field in ("path","receipt","hash","reference","stream","entity"):
        bad=deepcopy(proof)
        if field=="path":
            bad["groups"]["paths"][0][0][1]="Invented history"
        elif field=="receipt":
            bad["receipt_no"]+=1
        elif field=="hash":
            bad["entry"]["summary"]="0"*64
            w=bad["entry"]
            body={k:w[k] for k in ("id","stream","seq","type","entity","summary","at")}
            w["hash"]=journal._sha(w["prev_hash"]+journal._canonical(body))
        elif field=="reference":
            bad["groups"]["lines"][0]=True
        elif field=="stream":
            bad["entry"]["stream"]="device:foreign"
        else:
            bad["entry"]["entity"]=str(uuid.uuid4())
        with office(shop) as s,pytest.raises(group_proof.InvalidProof):
            group_proof.verify(s,"t-a",device_id,bad)
    # Attacker knows the original money and can construct a perfectly
    # self-consistent new hash chain, but it is NOT the centrally accepted link.
    forged = deepcopy(proof)
    forged["groups"]["paths"][0][0][1] = "Invented but valid label"
    with till.f() as s:
        sale = s.scalar(select(Sale))
        summary = journal.sale_summary(sale,sale.lines)
    summary["reporting_groups"][0][1]=json.dumps(forged["groups"]["paths"][0],ensure_ascii=False,separators=(",",":"))
    forged["entry"]["summary"]=journal._sha(journal._canonical(summary))
    w=forged["entry"]
    old_hash=w["hash"]
    body={k:w[k] for k in ("id","stream","seq","type","entity","summary","at")}
    w["hash"]=journal._sha(w["prev_hash"]+journal._canonical(body))
    assert journal.wire_hash_ok(w) and w["hash"]!=old_hash
    with office(shop) as s,pytest.raises(group_proof.InvalidProof):
        group_proof.verify(s,"t-a",device_id,forged)
    w["hash"]=old_hash # original inbox hash but tampered wire itself
    with office(shop) as s,pytest.raises(group_proof.InvalidProof):
        group_proof.verify(s,"t-a",device_id,forged)
    with office(shop) as s,pytest.raises(group_proof.InvalidProof):
        group_proof.verify(s,"t-b",device_id,proof)
    assert [ln.reporting_group_path for ln in central(shop,SaleLine)]==[None,None]
    assert len(central(shop,Sale))==1 and sum(ln.gross_cents for ln in central(shop,SaleLine))==500
    assert len([r for r in central(shop,DeviceInbox) if r.entry_type=="sale"])==1


def test_group_proof_delivery_is_later_idempotent_and_never_resells(shop,till,kati,news):
    from concurrent.futures import ThreadPoolExecutor
    from axar_pos import group_proof, edge_sync
    from axar_pos.models import SaleGroupProof, SaleGroupReceiptProof, DeviceInbox, DrawerSession, OutboxEvent, DayClosure
    local = oversized_receipt(shop,till,kati,news)
    device_id = till.settings.edge_device_id
    entry_id = next(x.entry_id for x in till.rows(SyncOutbox) if x.entry_type == "sale")
    with till.f() as s:
        body = group_proof.prepare(s,"t-a",device_id,entry_id)
    assert body is not None
    # Close and issue the financial day before supplemental reporting evidence
    # arrives. The actual Z record and financial totals must remain identical.
    from test_drawer_sync import close
    [opened]=till.rows(DrawerSession)
    assert close(kati,opened.id,1500).status_code==200
    deliver(till)
    day=central(shop,Sale)[0].business_date.isoformat()
    z=shop["w"].admin().post("/api/v1/admin/day-closures",
                              {"location_id":shop["loc"],"business_date":day})
    assert z.status_code==201,z.text
    def closures():
        with office(shop) as s:
            return [tuple(getattr(row,c.name) for c in DayClosure.__table__.columns)
                    for row in s.scalars(select(DayClosure))]
    closed_day=closures()
    assert len(closed_day)==1
    original = shop["adm"].get("/api/v1/admin/sales-report").json()
    assert original["by_group"][0]["path"] is None and original["totals"]["net_cents"] == 500
    before = [(x.id,x.total_cents,x.vat_cents) for x in central(shop,Sale)]
    movement_count = len(central(shop,OutboxEvent))
    drawer = [(x.id,x.expected_cents,x.cash_sales_cents) for x in central(shop,DrawerSession)]
    def post(token, body):
        return shop["w"].c.post("/api/v1/sync/group-proof",json=body,headers={"X-Device-Token":token})
    assert shop["w"].c.post("/api/v1/sync/group-proof",json=body).status_code==401
    assert post(till.token,{**body,"receipt_no":False}).status_code==422
    assert central(shop,SaleGroupProof)==[]
    # Centre completes, but reply never arrives. Restart retains the pending
    # supplemental state without rolling back or replaying the money.
    def lost(token, body):
        assert post(token,body).status_code==200
        raise TimeoutError("lost reply")
    till.settings.central_group_proof=lost
    runner=edge_sync.Runner(till.app.state.request_factory,till.settings)
    assert not runner.proof_round()
    proof_rows=central(shop,SaleGroupProof)
    assert len(proof_rows)==2
    [receipt_proof]=central(shop,SaleGroupReceiptProof)
    with office(shop) as s:
        assert group_proof.stored_proof(s,"t-a",receipt_proof.inbox_id)==body
        assert group_proof.stored_proof(s,"t-b",receipt_proof.inbox_id) is None
    assert [r.path for r in proof_rows]==[ln.reporting_group_path for ln in local]
    after=shop["adm"].get("/api/v1/admin/sales-report").json()
    assert after["totals"]==original["totals"]
    assert sum(r["late_sales_cents"] for r in after["by_group"])==500
    assert all(r["late_evidence"] for r in after["by_group"])
    assert "Hilisem rühmatõend" in shop["adm"].get("/api/v1/admin/sales-report?format=csv&by=group").text
    out=next(x for x in till.rows(SyncOutbox) if x.entry_id==entry_id)
    assert out.status=="acked" and out.group_proof_status == "pending" and out.group_proof_next_at
    till.start()
    shop["w"].clock.at+=timedelta(minutes=6)
    runner=edge_sync.Runner(till.app.state.request_factory,till.settings)
    assert runner.proof_round()
    out=next(x for x in till.rows(SyncOutbox) if x.entry_id==entry_id)
    assert out.group_proof_status=="acked" and out.status=="acked"
    assert not runner.proof_round()
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(lambda _:post(till.token,body).status_code,range(4)))==[200]*4
    assert [(r.sale_line_id,r.path,r.inbox_id) for r in central(shop,SaleGroupProof)]==[(r.sale_line_id,r.path,r.inbox_id) for r in proof_rows]
    [later]=central(shop,SaleGroupReceiptProof)
    assert later.received_at==receipt_proof.received_at and later.wire==receipt_proof.wire
    assert [(x.id,x.total_cents,x.vat_cents) for x in central(shop,Sale)]==before
    assert [(x.id,x.expected_cents,x.cash_sales_cents) for x in central(shop,DrawerSession)]==drawer
    assert len(central(shop,OutboxEvent))==movement_count
    assert closures()==closed_day
    assert all(x.reporting_group_path is None for x in central(shop,SaleLine))
    assert len([r for r in central(shop,DeviceInbox) if r.entry_type=="sale"])==1
    # Existing immutable original receipt journal still verifies.
    with office(shop) as s:
        assert journal.verify(s,"t-a",journal.stream_for_register(shop["reg"]))["ok"]
    with till.f() as s:
        assert journal.verify(s,"t-a",f"device:{device_id}")["ok"]


def test_group_proof_scope_size_and_append_only(shop,till,kati,news,make_till,monkeypatch):
    from axar_pos import group_proof
    from axar_pos.models import SaleGroupProof, SaleGroupReceiptProof, AppendOnlyViolation
    from test_edge_setup import code_for
    from test_postgres import app_conn
    from sqlalchemy import text
    oversized_receipt(shop,till,kati,news)
    entry_id = next(x.entry_id for x in till.rows(SyncOutbox) if x.entry_type == "sale")
    with till.f() as s:
        body = group_proof.prepare(s,"t-a",till.settings.edge_device_id,entry_id)
    c=shop["w"].c
    def post(token, **kwargs):
        return c.post("/api/v1/sync/group-proof",headers={"X-Device-Token":token},**kwargs)
    with monkeypatch.context() as m:
        m.setattr(group_proof,"MAX_PROOF_BYTES",64)
        assert post(till.token,json=body).status_code==413
    assert post(till.token,content=b"[[[[not json").status_code==422
    other=make_till("other-proof")
    assert other.enroll(code_for(shop,loc="L2")).status_code==201
    assert post(other.token,json=body).status_code==422
    assert central(shop,SaleGroupProof)==[]
    assert post(till.token,json=body).status_code==200
    with pytest.raises(AppendOnlyViolation), office(shop) as s:
        row=s.scalar(select(SaleGroupProof))
        row.path="[]"
        s.flush()
    with pytest.raises(AppendOnlyViolation), office(shop) as s:
        s.scalar(select(SaleGroupReceiptProof)).local_receipt_no+=1
        s.flush()
    engine=shop["w"].app.state.admin_engine
    if engine.dialect.name=="postgresql":
        app=shop["w"].app
        with app_conn(app,"t-a") as conn:
            assert conn.scalar(text("SELECT count(*) FROM sale_group_proofs"))==2
            assert conn.scalar(text("SELECT count(*) FROM sale_group_receipt_proofs"))==1
        with app_conn(app,"t-b") as conn:
            assert conn.scalar(text("SELECT count(*) FROM sale_group_proofs"))==0
            assert conn.scalar(text("SELECT count(*) FROM sale_group_receipt_proofs"))==0
        with app_conn(app,None) as conn:
            assert conn.scalar(text("SELECT count(*) FROM sale_group_proofs"))==0
            assert conn.scalar(text("SELECT count(*) FROM sale_group_receipt_proofs"))==0
        from sqlalchemy.exc import DBAPIError
        with pytest.raises(DBAPIError),app_conn(app,"t-a") as conn:
            conn.execute(text("UPDATE sale_group_proofs SET path='[]'"))
        with pytest.raises(DBAPIError),app_conn(app,"t-a") as conn:
            conn.execute(text("DELETE FROM sale_group_proofs"))
        with pytest.raises(DBAPIError),app_conn(app,"t-a") as conn:
            conn.execute(text("UPDATE sale_group_receipt_proofs SET local_receipt_no=1"))
        with pytest.raises(DBAPIError),app_conn(app,"t-a") as conn:
            conn.execute(text("DELETE FROM sale_group_receipt_proofs"))
    revoked=shop["w"].admin().post(f"/api/v1/admin/devices/{till.settings.edge_device_id}/revoke",{})
    assert revoked.status_code==200
    assert post(till.token,json=body).status_code==401
    assert len(central(shop,SaleGroupProof))==2



def test_late_group_proof_refund_follows_original_line(shop,till,kati,news):
    from axar_pos import edge_sync
    from test_till_refund_stock import refund
    from test_edge_login import KATI, MART
    local=oversized_receipt(shop,till,kati,news)
    assert edge_sync.Runner(till.app.state.request_factory,till.settings).proof_round()
    till.unlock(MART)
    k=till.unlock(KATI)
    till.up=False
    # refund helper defaults to line 1 once
    refund(k,till,till.rows(Sale)[0].id,"late-group-refund")
    till.up=True
    deliver(till);deliver(till)
    assert waiting(shop)==[]
    rep=shop["adm"].get("/api/v1/admin/sales-report").json()
    assert rep["totals"]["net_cents"]==250
    old={x.reporting_group_path for x in local}
    assert {json.dumps(r["path"],ensure_ascii=False,separators=(",",":")) for r in rep["by_group"]}==old
    assert sum(r["late_refunds_cents"] for r in rep["by_group"])==250
    assert sum(r["net_cents"] for r in rep["by_group"])==250


def test_prior_edge_schema_can_deliver_original_oversized_proof(shop,till,kati,news):
    from axar_pos import group_proof, edge_sync
    from axar_pos.models import SaleGroupProof
    oversized_receipt(shop,till,kati,news)
    entry_id=next(x.entry_id for x in till.rows(SyncOutbox) if x.entry_type=="sale")
    with till.f() as s:
        before=group_proof.prepare(s,"t-a",till.settings.edge_device_id,entry_id)
    # Simulate the precise MS1f SQLite schema before 0059. Original money and
    # journal rows persist; upgraded proof status NULL must not lose evidence.
    with till.app.state.admin_engine.begin() as c:
        c.exec_driver_sql("DROP INDEX ix_sync_outbox_group_proof")
        c.exec_driver_sql("ALTER TABLE sync_outbox DROP COLUMN group_proof_status")
        c.exec_driver_sql("ALTER TABLE sync_outbox DROP COLUMN group_proof_next_at")
        c.exec_driver_sql("DROP TABLE sale_group_proofs")
        c.exec_driver_sql("DROP TABLE sale_group_receipt_proofs")
    till.start()
    with till.f() as s:
        assert group_proof.prepare(s,"t-a",till.settings.edge_device_id,entry_id)==before
    assert edge_sync.Runner(till.app.state.request_factory,till.settings).proof_round()
    assert len(central(shop,SaleGroupProof))==2
    assert [s.total_cents for s in central(shop,Sale)]==[500]
