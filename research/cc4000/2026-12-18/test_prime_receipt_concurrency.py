"""Independent receiving acceptance on #196. Synthetic, isolated API/DB tests."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import perf_counter

import pytest
from sqlalchemy import select

from axar_pos import inventory
from axar_pos.models import OutboxEvent, StockMovement
from test_inventory import KG, inv  # noqa: F401


def request(inv, n, suffix):
    m = inv["m"]
    p = m.post(f"/api/v1/inventory/items/{inv['potato']}/packs", {
        "name": "Kott 2,5 kg", "qty_micro": 2_500_000, "supplier_id": inv["sup"]})
    assert p.status_code == 201, p.text
    bag = p.json()["id"]
    body = {"supplier_id": inv["sup"], "doc_type": "delivery_note", "doc_no": suffix,
            "doc_date": "2026-03-10", "warehouse_id": inv["wh"], "freight_cents": 0,
            "lines": [{"item_id": inv["potato"], "net_cents": 2500, "vat_rate_bp": 0,
                       "pack_id": bag, "pack_count": 2} for _ in range(n)]}
    return bag, body


def race(action, count=4):
    together = Barrier(count, timeout=10)
    def call(_):
        together.wait()
        return action()
    with ThreadPoolExecutor(max_workers=count) as pool:
        return list(pool.map(call, range(count)))


def movements(inv, document_id=None):
    with inv["app"].state.session_factory() as s:
        rows = list(s.scalars(select(StockMovement).where(StockMovement.kind == "receipt")))
        return [(r.qty_micro,r.value_cents) for r in rows if document_id is None or r.ref_id == document_id]


def stock_events(inv, document_id):
    with inv["app"].state.session_factory() as s:
        rows = list(s.scalars(select(OutboxEvent).where(OutboxEvent.type == "stock.changed")))
        return [r.id for r in rows if json.loads(r.payload).get("ref_id") == document_id]


@pytest.mark.parametrize("line_count", [10, 100, 500])
def test_duplicate_receipt_submit_and_post_once_after_pack_refresh(inv, line_count):
    m = inv["m"]
    pack, payload = request(inv, line_count, f"RACE-{line_count}")
    t = perf_counter()
    submissions = race(lambda: m.post("/api/v1/inventory/documents", payload))
    elapsed_create = perf_counter() - t
    assert sorted(x.status_code for x in submissions) == [201,409,409,409], [x.text for x in submissions]
    note = next(x.json() for x in submissions if x.status_code == 201)
    assert note["status"] == "draft" and all(x["qty_micro"] == 5 * KG for x in note["lines"])
    assert movements(inv) == []

    assert m.put(f"/api/v1/inventory/packs/{pack}", {"active": False}).status_code == 200
    replace = m.post(f"/api/v1/inventory/items/{inv['potato']}/packs", {
        "name": "Kott 3 kg", "qty_micro": 3 * KG, "supplier_id": inv["sup"]})
    assert replace.status_code == 201, replace.text
    stale = m.post("/api/v1/inventory/documents", {**payload, "doc_no": "STALE"})
    assert stale.status_code == 422, stale.text

    url = f"/api/v1/inventory/documents/{note['id']}/post"
    t = perf_counter()
    confirmations = race(lambda: m.post(url))
    elapsed_post = perf_counter() - t
    assert sorted(x.status_code for x in confirmations) == [200,409,409,409], [x.text for x in confirmations]
    posted = next(x.json() for x in confirmations if x.status_code == 200)
    assert posted["status"] == "posted" and all(x["qty_micro"] == 5 * KG for x in posted["lines"])
    assert movements(inv, note["id"]) == [(5 * KG,2500)] * line_count
    assert len(stock_events(inv, note["id"])) == 1
    print(f"rows={line_count} create_wave_seconds={elapsed_create:.3f} post_wave_seconds={elapsed_post:.3f}")


def test_api_rejects_1000_rows_without_creating_a_document_or_moving_stock(inv):
    _, payload = request(inv, 1000, "OVER-CAP")
    m = inv["m"]
    r = m.post("/api/v1/inventory/documents", payload)
    assert r.status_code == 422, r.text
    assert m.get("/api/v1/inventory/documents").json() == [] and movements(inv) == []


def test_receipt_post_failure_before_commit_rolls_back_and_retry_posts_once(inv, monkeypatch):
    _, payload = request(inv, 10, "RETRY-AFTER-FAILURE")
    m = inv["m"]
    r = m.post("/api/v1/inventory/documents", payload)
    assert r.status_code == 201, r.text
    doc_id = r.json()["id"]
    url = f"/api/v1/inventory/documents/{doc_id}/post"
    real = inventory._stock_changed
    def fail_before_commit(*args, **kwargs):
        real(*args, **kwargs)
        raise RuntimeError("synthetic receipt failure before commit")
    monkeypatch.setattr(inventory, "_stock_changed", fail_before_commit)
    with pytest.raises(RuntimeError, match="synthetic receipt failure before commit"):
        m.post(url)
    assert movements(inv) == []
    assert stock_events(inv, doc_id) == []
    doc = next(x for x in m.get("/api/v1/inventory/documents").json() if x["id"] == doc_id)
    assert doc["status"] == "draft"
    monkeypatch.setattr(inventory, "_stock_changed", real)
    assert m.post(url).status_code == 200
    assert m.post(url).status_code == 409
    assert movements(inv, doc_id) == [(5 * KG,2500)] * 10
    assert len(stock_events(inv, doc_id)) == 1
