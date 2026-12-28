"""PRIME 27.12: a deterministic, hostile synthetic business day.

Ten locations, twenty tills, two tenants, real receipt and refund APIs, varied
location-specific stock cost, retries, delayed workers, simulated worker death
after an uncommitted stock movement, and late invoices. No live integrations.
The independent oracle is integer input arithmetic, not application reports.
"""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import random
import statistics
import threading
import time

import pytest
from sqlalchemy import select

from axar_pos import events, worker
from axar_pos.models import Register, Sale, Refund
from test_inventory import KG, deliver
from test_load_10_outlets import _setup_outlets, _vat


class WorkerDied(BaseException):
    pass


def test_prime_twenty_tills_crash_replay_and_late_cost(a, b, app, settings, clock):
    regs = _setup_outlets(app)
    manager = a.as_role("manager")
    inventory = "/api/v1/inventory"
    def created(response):
        assert response.status_code == 201, response.text
        return response.json()["id"]
    item = created(manager.post(inventory + "/items", {
        "sku": "NATO-SYNTH", "name": "Sünteetiline pudel", "kind": "resale", "uom": "pcs"}))
    supplier = created(manager.post(inventory + "/suppliers", {"code": "TEST-SUP", "name": "Testitarnija"}))
    assert manager.post(inventory + "/sell-item", {
        "product_id": a.product_id("KOHV"), "item_id": item}).status_code == 200
    with app.state.session_factory() as session:
        reg_place = dict(session.execute(select(Register.id, Register.location_id).where(
            Register.tenant_id == "t-a")).all())
    places = sorted(set(reg_place.values()))
    evidence = {}
    for i, place in enumerate(places):
        wh = created(manager.post(inventory + "/warehouses", {
            "location_id": place, "code": f"STRESS-{i}", "name": f"Ladu {i}", "is_default": True}))
        source = {"m": manager, "wh": wh, "potato": item, "sup": supplier}
        unit = 100 + 10 * i
        note = deliver(source, doc_no=f"STRESS-NOTE-{i}", qty=100 * KG, net=100 * unit)
        evidence[place] = (source, unit, note)
    start = threading.Barrier(len(regs) + 1)
    timings = []
    time_lock = threading.Lock()
    busy = []
    product = a.product_id("KOHV")

    def send(api, path, body, key=None):
        # A server_busy response is an availability observation, never approval.
        # Retry money intents only with the identical key/body, no new charge.
        hdr = {"Idempotency-Key": key} if key else {}
        for attempt in range(4 if key else 1):
            t = time.perf_counter()
            r = api.post(path, body, headers=hdr)
            with time_lock:
                timings.append(time.perf_counter() - t)
                if r.status_code == 503:
                    busy.append((path, attempt))
            if r.status_code != 503:
                return r
            if key:
                time.sleep(.15 * (attempt + 1))
        return r

    def till(reg):
        rng = random.Random(273100 + reg)
        start.wait(timeout=45)
        assert send(a, "/api/v1/drawer/open", {
            "register_id": reg, "opening_float_cents": 10_000}).status_code == 201
        out = {"reg": reg, "sold": 0, "back": 0, "refunded": 0, "vat": 0,
               "refund_vat": 0, "receipts": [], "refunds": []}
        for n in range(8):
            qty = rng.randint(1, 4)
            key = f"stress-sale-{reg}-{n:02}"
            body = {"register_id": reg, "tendered_cents": 250 * qty,
                    "lines": [{"product_id": product, "quantity": qty}]}
            r = send(a, "/api/v1/sales/cash", body, key)
            assert r.status_code == 201, r.text
            sale = r.json()
            assert sale["total_cents"] == qty * 250
            out["receipts"].append(sale["id"])
            out["sold"] += qty
            line_vat = _vat(qty * 250)
            out["vat"] += line_vat
            if n in (1, 4, 7):
                replay = send(a, "/api/v1/sales/cash", body, key)
                assert replay.status_code == 200 and replay.json()["id"] == sale["id"], replay.text
                conflict = send(a, "/api/v1/sales/cash", {
                    **body, "tendered_cents": 250 * (qty + 1),
                    "lines": [{"product_id": product, "quantity": qty + 1}]}, key)
                assert conflict.status_code == 409, conflict.text
            if n in (2, 6):
                returned = rng.randint(1, qty)
                disposition = "restock" if n == 2 else "waste"
                line = {"line_no": 1, "quantity": returned, "disposition": disposition}
                if disposition == "waste":
                    line["waste_reason"] = "Sünteetiline kahjustus"
                rfbody = {"register_id": reg, "lines": [line], "reason": "Sünteetiline tagastus"}
                rfkey = f"stress-refund-{reg}-{n:02}"
                rfpath = f"/api/v1/sales/{sale['id']}/refunds"
                rf = send(manager, rfpath, rfbody, rfkey)
                assert rf.status_code == 201, rf.text
                replay = send(manager, rfpath, rfbody, rfkey)
                assert replay.status_code == 200 and replay.json()["id"] == rf.json()["id"], replay.text
                out["refunds"].append(rf.json()["id"])
                out["refunded"] += returned
                out["refund_vat"] += (2 * line_vat * returned + qty) // (2 * qty)
                out["back"] += returned if disposition == "restock" else 0
        drawer = a.get(f"/api/v1/registers/{reg}/drawer").json()["drawer"]
        counted = 10_000 + 250 * (out["sold"] - out["refunded"])
        closed = send(a, f"/api/v1/drawer/{drawer['id']}/close", {"counted_cents": counted})
        assert closed.status_code == 200, closed.text
        assert (closed.json()["expected_cents"], closed.json()["variance_cents"]) == (counted, 0)
        return out

    def other_tenant():
        start.wait(timeout=45)
        reg = b.register_id("R1")
        b.open_drawer(1000)
        result = []
        for n in range(7):
            r = b.sell([("B-SECRET", 1)], 1000, key=f"stress-other-{n}")
            assert r.status_code == 201, r.text
            result.append(r.json()["id"])
        return result

    wall = time.perf_counter()
    with ThreadPoolExecutor(max_workers=len(regs) + 1) as pool:
        futures = [pool.submit(till, reg) for reg in regs]
        other_future = pool.submit(other_tenant)
        tills = [f.result() for f in futures]
        outsiders = other_future.result()
    def stock_rows():
        return {x["warehouse_id"]: (x["qty_micro"] // KG, x["value_cents"])
                for x in manager.get(inventory + "/stock").json() if x["item_id"] == item}
    initial = {src["wh"]: (100, unit * 100) for src, unit, _ in evidence.values()}
    assert stock_rows() == initial  # worker deliberately delayed
    # Crash inside actual stock consumer, after the effect and before the
    # database transaction commits. The old worker lease must not be stolen.
    real = events.CONSUMERS["stock.consume"]
    def crash_on_sale(session, ev):
        real(session, ev)
        if ev.type == "pos.sale.completed":
            session.flush()
            raise WorkerDied()
    with pytest.raises(WorkerDied):
        events.run_consumer(app.state.request_factory, "stock.consume", "t-a",
                            worker="stress-dead", now=clock(), handler=crash_on_sale, batch=2000)
    assert stock_rows() == initial
    locked = events.run_consumer(app.state.request_factory, "stock.consume", "t-a",
                                 worker="stress-fresh", now=clock())
    assert locked.not_leased
    clock.at += events.LEASE + timedelta(seconds=1)
    for _ in range(30):
        result = worker.run_once(app.state.request_factory, settings, "stress-fresh")
        assert all(not x.failed and not x.dead_lettered and not x.blocked for x in result.values()), result
        if not any(x.processed for x in result.values()):
            break
    else:
        pytest.fail("worker failed to drain")
    taken = defaultdict(int)
    for t in tills:
        taken[reg_place[t["reg"]]] += t["sold"] - t["back"]
    before_invoice = {src["wh"]: (100 - taken[place], (100 - taken[place]) * unit)
                      for place, (src, unit, _) in evidence.items()}
    assert stock_rows() == before_invoice
    # Price adjustment touches original stock and actual goods used, not other warehouses.
    for i, (place, (src, unit, note)) in enumerate(evidence.items()):
        deliver(src, doc_no=f"STRESS-INVOICE-{i}", qty=100 * KG, net=100 * (unit + 50),
                doc_type="invoice", matches=note)
    expected = {src["wh"]: (100 - taken[place], (100 - taken[place]) * (unit + 50))
                for place, (src, unit, _) in evidence.items()}
    assert stock_rows() == expected
    for _ in range(10):
        worker.run_once(app.state.request_factory, settings, "stress-replay")
    assert stock_rows() == expected
    totals = manager.get(inventory + "/reconciliation").json()
    assert totals["ok"], totals
    expected_cost = sum(taken[place] * (unit + 50) for place, (_, unit, _) in evidence.items())
    assert (totals["cogs_cents"], totals["stock_value_cents"], totals["price_variance_open_cents"]) == (
        expected_cost, sum(value for _, value in expected.values()), 0)
    report = a.get("/api/v1/reports/daily", params={"business_date": "2026-03-10"}).json()
    assert (report["sale_count"], report["refund_count"], report["net_total_cents"],
            report["net_cash_cents"], report["net_vat_cents"]) == (
        160, 40, sum((t["sold"]-t["refunded"])*250 for t in tills),
        sum((t["sold"]-t["refunded"])*250 for t in tills),
        sum(t["vat"]-t["refund_vat"] for t in tills))
    with app.state.session_factory() as s:
        sales = list(s.scalars(select(Sale).where(Sale.tenant_id == "t-a")))
        refunds = list(s.scalars(select(Refund).where(Refund.tenant_id == "t-a")))
        assert len(sales) == 160 and len(refunds) == 40
        assert sorted(x.receipt_no for x in sales) == list(range(1, 161))
        assert sorted(x.refund_no for x in refunds) == list(range(1, 41))
    assert b.get(f"/api/v1/sales/{tills[0]['receipts'][0]}").status_code == 404
    assert a.get(f"/api/v1/sales/{outsiders[0]}").status_code == 404
    for api in (a, b):
        rec = api.as_role("manager").get("/api/v1/admin/reconciliation").json()
        bad = {x["check"]:x for x in rec["checks"] if x["status"] != "ok"}
        assert rec["ok"] and set(bad) <= {"R8.books_export"}, bad
    timings.sort()
    print(f"STRESS: {len(regs)} tills, {len(timings)} timed calls, busy={len(busy)}, "
          f"p50={statistics.median(timings)*1000:.0f}ms "
          f"p95={timings[int(len(timings)*.95)]*1000:.0f}ms "
          f"p99={timings[int(len(timings)*.99)]*1000:.0f}ms, "
          f"wall={time.perf_counter()-wall:.1f}s, COGS={expected_cost}, "
          f"stock={sum(v for _, v in expected.values())}")


def test_killed_worker_process_never_leaves_half_a_stock_movement(k, clock, tmp_path):
    """Kill a real separate worker process while its transaction is open."""
    import os
    from pathlib import Path
    import subprocess
    import sys

    from test_late_invoice_refund import doc, stock
    doc(k, "KILL-NOTE", 10 * KG, 1000)
    sale = k["a"].sell([("COLA", 2)], 500, key="kill-worker-0001")
    assert sale.status_code == 201, sale.text
    marker = tmp_path / "inside-open-stock-transaction"
    script = """
import os, time
from datetime import datetime
from pathlib import Path
from axar_pos import consumers, events
from axar_pos.db import make_engine, request_factory
factory = request_factory(make_engine(os.environ['AXAR_STRESS_DB']))
real = events.CONSUMERS['stock.consume']
def pause(s, ev):
    real(s, ev)
    if ev.type == 'pos.sale.completed':
        s.flush()
        Path(os.environ['AXAR_STRESS_MARKER']).write_text('uncommitted')
        time.sleep(120)
events.run_consumer(factory, 'stock.consume', 't-a',
                    worker='killed-process', now=datetime.fromisoformat(os.environ['AXAR_STRESS_NOW']),
                    handler=pause)
"""
    env = {**os.environ, "AXAR_STRESS_DB": k["settings"].database_url,
           "AXAR_STRESS_MARKER": str(marker), "AXAR_STRESS_NOW": clock().isoformat()}
    with (tmp_path / "child.log").open("w") as log:
        proc = subprocess.Popen([sys.executable, "-c", script],
                                cwd=Path(__file__).resolve().parents[1], env=env,
                                stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 30
            while not marker.exists() and proc.poll() is None and time.monotonic() < deadline:
                time.sleep(.025)
            assert marker.exists(), "worker did not reach the uncommitted stock movement"
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=10)
    assert proc.returncode != 0
    assert stock(k) == (10, 1000)
    factory = k["app"].state.request_factory
    assert events.run_consumer(factory, "stock.consume", "t-a",
                               worker="restarted", now=clock()).not_leased
    clock.at += events.LEASE + timedelta(seconds=1)
    for _ in range(3):
        worker.run_once(factory, k["settings"], "restarted")
    assert stock(k) == (8, 800)
    rec = k["m"].get("/api/v1/inventory/reconciliation").json()
    assert rec["ok"] and rec["cogs_cents"] == 200
    from axar_pos.models import StockMovement
    with k["app"].state.session_factory() as s:
        rows = list(s.scalars(select(StockMovement).where(
            StockMovement.ref_id == sale.json()["id"], StockMovement.kind == "sale_consumption")))
        assert len(rows) == 1 and rows[0].qty_micro == -2 * KG and rows[0].cogs_cents == 200


from test_late_invoice_refund import k  # noqa:F401 fixture
