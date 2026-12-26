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


def test_group_metadata_never_strands_an_otherwise_sendable_large_receipt(shop,till,kati,news):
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
        assert _migrate(database_urls[1],"head")[0]=="0058"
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
