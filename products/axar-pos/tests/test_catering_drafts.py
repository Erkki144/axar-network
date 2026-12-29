"""Saved internal event estimates: no booking, money or stock effects."""
from datetime import timedelta

from sqlalchemy import func, select

from axar_pos.models import Sale, StockMovement, CateringDraft, CateringDraftRevision, OutboxEvent
from test_inventory import inv, deliver, recipe, stock_of  # noqa:F401
from test_catering_preview import body
from test_catalog_pricing import approve, propose

P="/api/v1/inventory/catering"


def request(inv, *, key="draft-request-001", title="Õhtusöök looduses", revision=0, ident=None, **changes):
    values=body(inv, **changes)
    r=inv["m"].post(P+"/preview",values)
    assert r.status_code==200,r.text
    return {"draft_id":ident,"expected_revision":revision,"request_key":key,"title":title,
            "preview":values,"estimate_hash":r.json()["estimate_hash"]}


def counts(inv):
    with inv["app"].state.session_factory() as s:
        return tuple(s.scalar(select(func.count()).select_from(m)) for m in
                     (Sale,StockMovement,OutboxEvent))


def test_catering_saved_revision_survives_reload_and_price_change(a, inv, clock):
    deliver(inv);recipe(inv)
    before=counts(inv); stock=stock_of(inv,inv["potato"])
    req=request(inv)
    saved=inv["m"].post(P+"/drafts",req)
    assert saved.status_code==201,saved.text
    first=saved.json();ident=first["draft_id"]
    assert first["revision"]==1 and first["estimate"]["net_cents"]==20000
    assert inv["m"].post(P+"/drafts",req).json()==first
    assert inv["m"].post(P+"/drafts",{**req,"title":"Teine"}).status_code==409
    assert inv["m"].get(P+"/drafts?q=ÕHTU").json()[0]["draft_id"]==ident
    assert inv["m"].get(P+f"/drafts/{ident}").json()==first
    assert counts(inv)==before and stock_of(inv,inv["potato"])==stock
    clock.at+=timedelta(seconds=1)
    price=propose(a,inv["supp"],2480)
    assert approve(a,price["id"]).status_code==200
    # Saved historical estimate remains exact despite later approved price.
    assert inv["m"].get(P+f"/drafts/{ident}").json()==first
    assert inv["m"].post(P+"/drafts",req).json()==first
    req2=request(inv,key="draft-request-002",revision=1,ident=ident,guests=30)
    second=inv["m"].post(P+"/drafts",req2)
    assert second.status_code==201,second.text
    assert second.json()["revision"]==2 and second.json()["estimate"]["net_cents"]==60000
    assert inv["m"].get(P+f"/drafts/{ident}?revision=1").json()==first
    history=inv["m"].get(P+f"/drafts/{ident}/history").json()
    assert [r["revision"] for r in history]==[2,1]
    stale={**req2,"request_key":"draft-stale-003"}
    assert inv["m"].post(P+"/drafts",stale).status_code==409


def test_catering_stale_estimate_cannot_be_saved(a, inv, clock):
    deliver(inv);recipe(inv)
    req=request(inv)
    clock.at+=timedelta(seconds=1)
    price=propose(a,inv["supp"],2480)
    assert approve(a,price["id"]).status_code==200
    assert inv["m"].post(P+"/drafts",req).status_code==409
    assert inv["m"].get(P+"/drafts").json()==[]


def test_catering_draft_tenant_scope_and_append_only(inv,b):
    from pytest import raises
    from axar_pos.models import AppendOnlyViolation
    deliver(inv);recipe(inv)
    saved=inv["m"].post(P+"/drafts",request(inv))
    assert saved.status_code==201,saved.text
    ident=saved.json()["draft_id"]
    other=b.as_role("manager")
    assert other.get(P+"/drafts").json()==[]
    assert other.get(P+f"/drafts/{ident}").status_code==404
    assert other.get(P+f"/drafts/{ident}/history").status_code==404
    with inv["app"].state.session_factory() as s:
        row=s.scalar(select(CateringDraftRevision).where(CateringDraftRevision.draft_id==ident))
        row.title="overwritten"
        with raises(AppendOnlyViolation):
            s.flush()
        s.rollback()
        row=s.get(CateringDraft,ident)
        s.delete(row)
        with raises(AppendOnlyViolation):s.flush()


def test_catering_concurrent_save_replay_and_version_conflict(inv):
    from concurrent.futures import ThreadPoolExecutor
    deliver(inv);recipe(inv)
    req=request(inv)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=list(pool.map(lambda _:inv["m"].post(P+"/drafts",req),range(2)))
    assert sorted(r.status_code for r in responses)==[200,201],[r.text for r in responses]
    assert responses[0].json()==responses[1].json()
    ident=responses[0].json()["draft_id"]
    revisions=[request(inv,key=f"new-revision-00{i}",revision=1,ident=ident,guests=20+i) for i in [1,2]]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda r:inv["m"].post(P+"/drafts",r),revisions))
    assert sorted(r.status_code for r in results)==[201,409],[r.text for r in results]
    assert [r["revision"] for r in inv["m"].get(P+f"/drafts/{ident}/history").json()]==[2,1]


def test_catering_postgres_draft_storage_grants_and_protected_downgrade(inv,database_urls):
    import pytest
    if not database_urls[1]:
        pytest.skip("actual PostgreSQL grants/RLS require PostgreSQL")
    from test_postgres import app_conn
    from test_offline_authority import _migrate
    from sqlalchemy import text
    from sqlalchemy.exc import ProgrammingError
    deliver(inv);recipe(inv)
    saved=inv["m"].post(P+"/drafts",request(inv))
    assert saved.status_code==201,saved.text
    for table in ("catering_drafts","catering_draft_revisions"):
        with app_conn(inv["app"],"t-a") as conn:
            assert conn.scalar(text(f"SELECT count(*) FROM {table}"))==1
        with app_conn(inv["app"],"t-b") as conn:
            assert conn.scalar(text(f"SELECT count(*) FROM {table}"))==0
        with app_conn(inv["app"],"t-a") as conn,pytest.raises(ProgrammingError,match="permission denied"):
            conn.execute(text(f"UPDATE {table} SET created_by='changed'"))
    with pytest.raises(RuntimeError,match="Catering draft evidence"):
        _migrate(database_urls[1],"0099",down=True)
