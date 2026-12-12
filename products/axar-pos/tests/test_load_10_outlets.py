"""#60 (owner/AION 10.12): 10-outlet load test.

One tenant, 10 locations x 2 tills = 20 registers, all selling at the same
time through the HTTP API, while a second tenant sells in parallel. Every till
works like a real one (its own requests in order); the load is the 20 tills
plus the other tenant hitting the server together.

Per till: open drawer, 15 cash sales, a manager refund of one cup on every 5th
sale, one network retry with the same Idempotency-Key, close the drawer at the
expected amount. Every expected number is computed HERE from the inputs.

Runs on SQLite (writes serialised) and on PostgreSQL with the RLS-bound app
role (AXAR_TEST_PG), where the requests really run concurrently.

AXAR_LOAD_WORKERS=n overrides how many tills run at once (for measuring).
The printed latencies come from one Python process (client and server share
the GIL), so they show contention, not production capacity. Under full load
the waits are on the tenant-wide receipt counter (tenant_counters), whose row
lock is held from numbering until commit.

Setup note: locations and registers are inserted directly, because OFFICE
cannot create them yet (#27, xfail in test_golden_path.py).
"""

from __future__ import annotations

import os
import statistics
import threading
import time
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import select

from axar_pos import worker
from axar_pos.models import Location, Refund, Register, Sale

OUTLETS, TILLS_PER_OUTLET, SALES_PER_TILL = 10, 2, 15
COFFEE = 250                      # KOHV € 2.50, standard VAT, 5-cent multiple -> no cash rounding
FLOAT = 5_000
REFUND_EVERY = 5                  # sale 5, 10, 15 on every till get one cup back
RETRY_AT = 7                      # this sale is posted twice with the same key (lost response)
B_SALES = 15                      # tenant B: B-SECRET € 10.00
B_PRICE = 1_000
# PostgreSQL: all 20 tills and tenant B at once. SQLite has one writer and a
# 10 s busy timeout, so 21 queued writers time out there; it is the single-site
# dev/edge database, not the multi-outlet server, so it runs 4 tills at a time.
PG = bool(os.environ.get("AXAR_TEST_PG"))

# ------------------------------------------------- independent expectations
REGISTERS = OUTLETS * TILLS_PER_OUTLET                                  # 20
QTYS = [i % 3 + 1 for i in range(SALES_PER_TILL)]                       # 1,2,3,1,2,3,...
TILL_SALES = sum(QTYS) * COFFEE                                         # 7 500
TILL_REFUNDS = SALES_PER_TILL // REFUND_EVERY                           # 3
TILL_REFUNDED = TILL_REFUNDS * COFFEE                                   # 750
TILL_EXPECTED = FLOAT + TILL_SALES - TILL_REFUNDED                      # 11 750
SALE_COUNT = REGISTERS * SALES_PER_TILL                                 # 300
GROSS = REGISTERS * TILL_SALES                                          # 150 000
REFUND_COUNT = REGISTERS * TILL_REFUNDS                                 # 60
REFUNDED = REGISTERS * TILL_REFUNDED                                    # 15 000


def _vat(gross: int, bp: int = 2400) -> int:
    """VAT inside a gross amount, half-up (same rule as the receipts)."""
    return (gross * bp * 2 + (10_000 + bp)) // (2 * (10_000 + bp))


SALES_VAT = REGISTERS * sum(_vat(q * COFFEE) for q in QTYS)             # 20 x 1 450 = 29 000
# A refund of 1 of n cups takes half_up(line VAT / n) of the ORIGINAL line's VAT
# (services.py pro-rata rule), not the VAT of a fresh one-cup sale:
# n=2: 97/2 -> 49, n=1: 48, n=3: 145/3 -> 48  => 145 per till.
REFUND_VAT = REGISTERS * sum((2 * _vat(q * COFFEE) + q) // (2 * q)
                             for i, q in enumerate(QTYS, start=1) if i % REFUND_EVERY == 0)   # 2 900


def _setup_outlets(app) -> list[int]:
    """L1 (R1, R2) exists in the fixture; add L2..L10 with two tills each."""
    with app.state.session_factory.begin() as s:
        l1 = s.scalar(select(Location).where(Location.tenant_id == "t-a", Location.code == "L1"))
        for n in range(2, OUTLETS + 1):
            loc = Location(tenant_id="t-a", code=f"L{n}", name=f"Kohvik A {n}")
            s.add(loc)
            s.flush()
            for t in range(1, TILLS_PER_OUTLET + 1):
                s.add(Register(tenant_id="t-a", location_id=loc.id, code=f"L{n}-R{t}", name=f"L{n} kassa {t}"))
        s.flush()
        regs = s.scalars(select(Register.id).where(Register.tenant_id == "t-a").order_by(Register.id)).all()
        assert len({r.location_id for r in s.scalars(select(Register).where(Register.tenant_id == "t-a"))}) \
            == OUTLETS and l1 is not None
    assert len(regs) == REGISTERS
    return list(regs)


def test_ten_outlets_sell_in_parallel_and_every_number_adds_up(a, b, app):
    reg_ids = _setup_outlets(app)
    kohv, secret = a.product_id("KOHV"), b.product_id("B-SECRET")
    b_reg = b.register_id("R1")
    m = a.as_role("manager")
    workers = int(os.environ.get("AXAR_LOAD_WORKERS", 0)) or (REGISTERS + 1 if PG else 4)
    start = threading.Barrier(REGISTERS + 1) if workers > REGISTERS else None
    timings: list[float] = []
    t_lock = threading.Lock()

    def timed(fn, *args, **kw):
        t0 = time.perf_counter()
        r = fn(*args, **kw)
        with t_lock:
            timings.append(time.perf_counter() - t0)
        return r

    def till(reg: int) -> dict:
        if start:
            start.wait()
        d = timed(a.post, "/api/v1/drawer/open", {"register_id": reg, "opening_float_cents": FLOAT})
        assert d.status_code == 201, d.text
        sales, refunds = [], []
        for i, q in enumerate(QTYS, start=1):
            key = str(uuid.uuid4())
            body = {"register_id": reg, "tendered_cents": q * COFFEE,
                    "lines": [{"product_id": kohv, "quantity": q}]}
            r = timed(a.post, "/api/v1/sales/cash", body, {"Idempotency-Key": key})
            assert r.status_code == 201, r.text
            sale = r.json()
            if i == RETRY_AT:                                    # the till never saw the answer and retries
                again = timed(a.post, "/api/v1/sales/cash", body, {"Idempotency-Key": key})
                assert again.status_code == 200 and again.json()["id"] == sale["id"], again.text
            sales.append(sale)
            if i % REFUND_EVERY == 0:
                rf = timed(m.post, f"/api/v1/sales/{sale['id']}/refunds",
                           {"register_id": reg, "lines": [{"line_no": 1, "quantity": 1}],
                            "reason": "klient tagastas"}, {"Idempotency-Key": str(uuid.uuid4())})
                assert rf.status_code == 201, rf.text
                refunds.append(rf.json())
        drawer = a.get(f"/api/v1/registers/{reg}/drawer").json()["drawer"]
        closed = timed(a.post, f"/api/v1/drawer/{drawer['id']}/close", {"counted_cents": TILL_EXPECTED})
        assert closed.status_code == 200, closed.text
        return {"reg": reg, "sales": sales, "refunds": refunds, "closed": closed.json()}

    def tenant_b() -> list[dict]:
        if start:
            start.wait()
        assert b.post("/api/v1/drawer/open", {"register_id": b_reg, "opening_float_cents": FLOAT}).status_code == 201
        out = []
        for _ in range(B_SALES):
            r = b.post("/api/v1/sales/cash", {"register_id": b_reg, "tendered_cents": B_PRICE,
                                              "lines": [{"product_id": secret, "quantity": 1}]},
                       {"Idempotency-Key": str(uuid.uuid4())})
            assert r.status_code == 201, r.text
            out.append(r.json())
        return out

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(till, r) for r in reg_ids]
        b_fut = pool.submit(tenant_b)
        tills = [f.result() for f in futs]
        b_sales = b_fut.result()
    wall = time.perf_counter() - t0

    # -- every drawer closes exactly, nothing from another till leaks in
    for t in tills:
        c = t["closed"]
        assert (c["sale_count"], c["cash_sales_cents"], c["expected_cents"], c["variance_cents"]) == \
            (SALES_PER_TILL, TILL_SALES, TILL_EXPECTED, 0), (t["reg"], c)

    # -- numbering: tenant-wide gap-free, per till 1..15, refunds gap-free
    with app.state.session_factory() as s:
        a_sales = s.scalars(select(Sale).where(Sale.tenant_id == "t-a")).all()
        a_refunds = s.scalars(select(Refund).where(Refund.tenant_id == "t-a")).all()
        b_nos = sorted(s.scalars(select(Sale.receipt_no).where(Sale.tenant_id == "t-b")))
    assert sorted(x.receipt_no for x in a_sales) == list(range(1, SALE_COUNT + 1))
    per_reg = defaultdict(list)
    for x in a_sales:
        per_reg[x.register_id].append(x.register_receipt_no)
    assert {r: sorted(v) for r, v in per_reg.items()} == \
        {r: list(range(1, SALES_PER_TILL + 1)) for r in reg_ids}
    assert sorted(x.refund_no for x in a_refunds) == list(range(1, REFUND_COUNT + 1))
    assert b_nos == list(range(1, B_SALES + 1))                       # B's own sequence, untouched by A

    # -- daily report: totals and every register's row
    rpt = a.get("/api/v1/reports/daily", params={"business_date": "2026-03-10"}).json()
    assert (rpt["sale_count"], rpt["total_cents"], rpt["refund_count"], rpt["refund_total_cents"]) == \
        (SALE_COUNT, GROSS, REFUND_COUNT, REFUNDED)
    assert rpt["net_total_cents"] == GROSS - REFUNDED
    assert rpt["net_cash_cents"] == GROSS - REFUNDED
    assert rpt["net_vat_cents"] + rpt["refund_vat_cents"] == SALES_VAT
    assert rpt["refund_vat_cents"] == REFUND_VAT
    assert {r["register_id"]: (r["sale_count"], r["total_cents"], r["refund_count"], r["cash_refunded_cents"])
            for r in rpt["by_register"]} == \
        {r: (SALES_PER_TILL, TILL_SALES, TILL_REFUNDS, TILL_REFUNDED) for r in reg_ids}

    # -- tenant isolation under load
    b_rpt = b.get("/api/v1/reports/daily", params={"business_date": "2026-03-10"}).json()
    assert (b_rpt["sale_count"], b_rpt["total_cents"], b_rpt["refund_count"]) == (B_SALES, B_SALES * B_PRICE, 0)
    assert {r["register_id"] for r in b_rpt["by_register"]} == {b_reg}
    some_a = tills[0]["sales"][0]
    assert b.get(f"/api/v1/sales/{some_a['id']}").status_code == 404
    assert b.as_role("manager").post(f"/api/v1/sales/{some_a['id']}/refunds",
                                     {"register_id": b_reg, "lines": [{"line_no": 1, "quantity": 1}],
                                      "reason": "klient tagastas"}, {"Idempotency-Key": str(uuid.uuid4())}).status_code == 404
    assert a.get(f"/api/v1/sales/{b_sales[0]['id']}").status_code == 404
    assert not {x["id"] for x in a.get("/api/v1/sales").json()} & {x["id"] for x in b_sales}

    # -- events processed: reconciliation finds nothing wrong in either tenant
    for _ in range(10):
        if worker.run_once(app.state.request_factory, app.state.settings, "load-test") == 0:
            break
    for api in (a, b):
        rec = api.as_role("manager").get("/api/v1/admin/reconciliation").json()
        bad = {c["check"]: c for c in rec["checks"] if c["status"] != "ok"}
        assert rec["ok"] is True, bad
        assert set(bad) <= {"R8.books_export"}, bad          # accounting adapter is not in main (#8)

    calls = sorted(timings)
    print(f"\n[load] {'PG' if PG else 'SQLite'}: {REGISTERS} tills + tenant B, {workers} at once, "
          f"{len(calls)} timed calls in {wall:.1f}s; p50 {statistics.median(calls) * 1000:.0f} ms, "
          f"p95 {calls[int(len(calls) * 0.95)] * 1000:.0f} ms, max {calls[-1] * 1000:.0f} ms")
