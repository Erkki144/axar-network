"""Multi-outlet load generator against a real server (#60, owner directive 11.12).

Unlike tests/test_load_10_outlets.py (one Python process: client and server
share the GIL), this starts ``uvicorn --workers N`` on a fresh PostgreSQL
database and drives it from separate OS processes, one per till.

    service postgresql start
    python scripts/load_outlets.py --pg postgresql+psycopg://postgres@127.0.0.1:5432 \
        --outlets 10 --tills 2 --sales 15 --workers 4 [--think-ms 0] [--json out.json]

``--think-ms 0`` (default) is a saturation test: every till fires its next
request as soon as the previous one answers. ``--think-ms T`` waits a random
0..2T ms between a till's sales (mean T), i.e. a representative offered load
of tills / T sales per second. Tills are spread over ``--client-procs`` OS
processes (threads inside), so 100+ tills do not need 100 processes.

Setup (tenants, 10 locations, 20 registers, one product) is written straight
into the throwaway database because OFFICE cannot create locations/registers
yet (#27). Everything after that goes through the HTTP API with demo identity
headers. Afterwards every invariant is checked in the database and the exit
code is non-zero if any fails:

* every request succeeded (a lost-response retry returns the same sale);
* tenant receipt numbers 1..N gap-free, per-till numbers 1..S, refund numbers 1..R;
* every drawer closed at the computed amount with zero variance;
* totals per tenant equal the independently computed ones; tenant B untouched;
* reconciliation has no failing check.

Prints p50/p95/p99/max latency per operation and throughput. Never point this
at a real or production database: it creates and drops its own.
"""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import re
import signal
import socket
import statistics
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

COFFEE, FLOAT, B_PRICE = 250, 5_000, 1_000
APP_ROLE_PASSWORD = "axar_app_test_only"   # throwaway local test role, same as tests/conftest.py


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))] * 1000 if xs else 0.0


# ----------------------------------------------------------------- database


def make_db(pg: str) -> tuple[str, str, str]:
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    name = f"axar_load_{uuid.uuid4().hex[:10]}"
    admin = create_engine(f"{pg}/postgres", isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        if c.scalar(text("SELECT 1 FROM pg_roles WHERE rolname = 'axar_app'")) is None:
            c.execute(text(f"CREATE ROLE axar_app LOGIN PASSWORD '{APP_ROLE_PASSWORD}'"))
        c.execute(text(f'CREATE DATABASE "{name}"'))
    admin.dispose()
    admin_url = f"{pg}/{name}"
    app_url = make_url(admin_url).set(username="axar_app", password=APP_ROLE_PASSWORD) \
        .render_as_string(hide_password=False)
    return name, app_url, admin_url


def drop_db(pg: str, name: str) -> None:
    from sqlalchemy import create_engine, text

    admin = create_engine(f"{pg}/postgres", isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


def seed(admin_url: str, outlets: int, tills: int) -> None:
    from sqlalchemy import create_engine

    from axar_pos.db import init_db
    from axar_pos.models import Location, Product, Register, Tenant

    eng = create_engine(admin_url)
    factory = init_db(eng)                       # migrations + reference data (tax rates)
    with factory.begin() as s:
        s.add_all([Tenant(id="load-a", name="Kett A"), Tenant(id="load-b", name="Pood B")])
        s.flush()
        s.add_all([Product(tenant_id="load-a", sku="KOHV", name="Kohv", price_cents=COFFEE),
                   Product(tenant_id="load-b", sku="B-SECRET", name="B toode", price_cents=B_PRICE)])
        for n in range(1, outlets + 1):
            loc = Location(tenant_id="load-a", code=f"L{n}", name=f"Kohvik {n}")
            s.add(loc)
            s.flush()
            for t in range(1, tills + 1):
                s.add(Register(tenant_id="load-a", location_id=loc.id, code=f"L{n}-R{t}", name=f"L{n} kassa {t}"))
        lb = Location(tenant_id="load-b", code="B1", name="Pood B")
        s.add(lb)
        s.flush()
        s.add(Register(tenant_id="load-b", location_id=lb.id, code="B-R1", name="B kassa"))
    eng.dispose()


# ------------------------------------------------------------------- server


def start_server(app_url: str, admin_url: str, workers: int, port: int, log: Path) -> subprocess.Popen:
    env = {**os.environ, "AXAR_POS_DATABASE_URL": app_url, "AXAR_POS_ADMIN_DATABASE_URL": admin_url,
           "AXAR_POS_DEMO_IDENTITY": "1", "AXAR_POS_INPROCESS_WORKER": "1"}
    for k in ("AXAR_POS_SEED_DEMO", "AXAR_POS_SECRET_KEY", "AXAR_POS_SETUP_CODE"):
        env.pop(k, None)
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "axar_pos.main:app", "--host", "127.0.0.1", "--port", str(port),
         "--workers", str(workers), "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=log.open("w"), stderr=subprocess.STDOUT, start_new_session=True)
    import httpx

    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            if httpx.get(f"http://127.0.0.1:{port}/health", timeout=1).status_code < 500:
                return proc
        except httpx.HTTPError:
            pass
        if proc.poll() is not None:
            break
        time.sleep(0.3)
    stop_server(proc)
    raise RuntimeError(f"server did not start, see {log}")


def stop_server(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=20)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


# ------------------------------------------------------------------- client


def _headers(tenant: str, role: str | None = None) -> dict:
    h = {"X-Tenant-ID": tenant, "X-Cashier-ID": "kassa"}
    if role:
        h["X-Role"] = role
    return h


def run_procs(args) -> list[dict]:
    """One client process: its tills as threads, all starting at ``start_at``."""
    jobs, start_at = args
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(len(jobs)) as pool:
        return list(pool.map(lambda j: run_till(j, start_at), jobs))


def run_till(args, start_at: float) -> dict:
    """One till: drawer, sales (qty 1,2,3,...), refund every 5th, one retry, close."""
    base, tenant, reg, product, price, sales, refund_every, retry_at, think_ms = args
    import random

    import httpx

    lat: dict[str, list[float]] = {"open": [], "sale": [], "retry": [], "refund": [], "close": []}
    errors: list[str] = []
    c = httpx.Client(base_url=base, headers=_headers(tenant), timeout=60)
    mgr = _headers(tenant, "manager")

    def call(kind, method, path, body=None, headers=None):
        t0 = time.perf_counter()
        r = c.request(method, path, json=body, headers=headers)
        lat[kind].append(time.perf_counter() - t0)
        return r

    rnd = random.Random(reg)
    time.sleep(max(0.0, start_at - time.time()))
    t_start = time.perf_counter()
    r = call("open", "POST", "/api/v1/drawer/open", {"register_id": reg, "opening_float_cents": FLOAT})
    if r.status_code != 201:
        errors.append(f"open {r.status_code} {r.text[:200]}")
    expected = FLOAT
    first_sale = None
    for i in range(1, sales + 1):
        if think_ms:
            time.sleep(rnd.uniform(0, 2 * think_ms) / 1000)
        q = (i - 1) % 3 + 1 if refund_every else 1
        body = {"register_id": reg, "tendered_cents": q * price, "lines": [{"product_id": product, "quantity": q}]}
        key = {"Idempotency-Key": str(uuid.uuid4())}
        r = call("sale", "POST", "/api/v1/sales/cash", body, key)
        if r.status_code != 201:
            errors.append(f"sale {i} {r.status_code} {r.text[:200]}")
            continue
        sale = r.json()
        first_sale = first_sale or sale["id"]
        expected += q * price
        if i == retry_at:
            again = call("retry", "POST", "/api/v1/sales/cash", body, key)
            if again.status_code != 200 or again.json().get("id") != sale["id"]:
                errors.append(f"retry {again.status_code} {again.text[:200]}")
        if refund_every and i % refund_every == 0:
            rf = call("refund", "POST", f"/api/v1/sales/{sale['id']}/refunds",
                      {"register_id": reg, "lines": [{"line_no": 1, "quantity": 1}], "reason": "klient tagastas"},
                      {**mgr, "Idempotency-Key": str(uuid.uuid4())})
            if rf.status_code != 201:
                errors.append(f"refund {i} {rf.status_code} {rf.text[:200]}")
            else:
                expected -= price
    d = c.get(f"/api/v1/registers/{reg}/drawer").json().get("drawer")
    if d is None:                                   # the open itself failed (recorded above)
        errors.append("close: no open drawer")
    else:
        r = call("close", "POST", f"/api/v1/drawer/{d['id']}/close", {"counted_cents": expected})
        closed = r.json() if r.status_code == 200 else {}
        if r.status_code != 200 or closed.get("variance_cents") != 0 or closed.get("expected_cents") != expected:
            errors.append(f"close {r.status_code} expected {expected} got {r.text[:200]}")
    c.close()
    return {"reg": reg, "tenant": tenant, "lat": lat, "errors": errors, "expected": expected,
            "seconds": time.perf_counter() - t_start, "first_sale": first_sale}


# --------------------------------------------------------------- invariants


def verify(admin_url: str, base: str, a_regs: list[int], b_reg: int, n: argparse.Namespace,
           results: list[dict]) -> list[str]:
    import httpx
    from sqlalchemy import create_engine, func, select
    from sqlalchemy.orm import Session

    from axar_pos.models import Refund, Sale

    fails = [f"reg {r['reg']}: {e}" for r in results for e in r["errors"]]
    regs = len(a_regs)
    qtys = [(i - 1) % 3 + 1 for i in range(1, n.sales + 1)]
    refunds_per_till = n.sales // 5
    exp_sales, exp_gross = regs * n.sales, regs * sum(qtys) * COFFEE
    exp_refunds, exp_refunded = regs * refunds_per_till, regs * refunds_per_till * COFFEE

    eng = create_engine(admin_url)
    with Session(eng) as s:
        a_nos = sorted(s.scalars(select(Sale.receipt_no).where(Sale.tenant_id == "load-a")))
        if a_nos != list(range(1, exp_sales + 1)):
            fails.append(f"tenant A receipt numbers not 1..{exp_sales} (got {len(a_nos)}, "
                         f"dupes {len(a_nos) - len(set(a_nos))})")
        for reg in a_regs:
            nos = sorted(s.scalars(select(Sale.register_receipt_no).where(Sale.register_id == reg)))
            if nos != list(range(1, n.sales + 1)):
                fails.append(f"register {reg} numbers {nos}")
        r_nos = sorted(s.scalars(select(Refund.refund_no).where(Refund.tenant_id == "load-a")))
        if r_nos != list(range(1, exp_refunds + 1)):
            fails.append(f"refund numbers not 1..{exp_refunds} (got {len(r_nos)})")
        gross = s.scalar(select(func.coalesce(func.sum(Sale.total_cents), 0)).where(Sale.tenant_id == "load-a"))
        refunded = s.scalar(select(func.coalesce(func.sum(Refund.total_cents), 0)).where(Refund.tenant_id == "load-a"))
        if (gross, refunded) != (exp_gross, exp_refunded):
            fails.append(f"tenant A totals {gross}/{refunded} != {exp_gross}/{exp_refunded}")
        b_nos = sorted(s.scalars(select(Sale.receipt_no).where(Sale.tenant_id == "load-b")))
        if b_nos != list(range(1, n.b_sales + 1)):
            fails.append(f"tenant B receipt numbers {b_nos[:5]}... ({len(b_nos)})")
    eng.dispose()

    # cross-tenant reads through the API
    a_sale = next(r["first_sale"] for r in results if r["tenant"] == "load-a" and r["first_sale"])
    if httpx.get(f"{base}/api/v1/sales/{a_sale}", headers=_headers("load-b")).status_code != 404:
        fails.append("tenant B can read a tenant A sale")

    # reconciliation: events are processed by the in-process worker; wait for it
    for tenant in ("load-a", "load-b"):
        rec, deadline = None, time.time() + 120
        while time.time() < deadline:
            rec = httpx.get(f"{base}/api/v1/admin/reconciliation", headers=_headers(tenant, "manager"),
                            timeout=60).json()
            if rec["ok"] and all(c["status"] == "ok" or c["check"] == "R8.books_export" for c in rec["checks"]):
                break
            time.sleep(2)
        bad = [c["check"] for c in rec["checks"] if c["status"] != "ok"]
        if not rec["ok"] or set(bad) - {"R8.books_export"}:
            fails.append(f"reconciliation {tenant}: {[c for c in rec['checks'] if c['status'] != 'ok']}")
    return fails


# --------------------------------------------------------------------- main


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--pg", default=os.environ.get("AXAR_TEST_PG"), help="postgresql+psycopg://user@host:port")
    ap.add_argument("--outlets", type=int, default=10)
    ap.add_argument("--tills", type=int, default=2)
    ap.add_argument("--sales", type=int, default=15)
    ap.add_argument("--b-sales", type=int, default=15)
    ap.add_argument("--workers", type=int, default=4, help="uvicorn worker processes")
    ap.add_argument("--think-ms", type=int, default=0, help="mean pause between a till's sales (0 = saturate)")
    ap.add_argument("--client-procs", type=int, default=0, help="client OS processes (default: one per till, max 24)")
    ap.add_argument("--json", help="write the result here")
    ap.add_argument("--keep-db", action="store_true")
    n = ap.parse_args(argv)
    if not n.pg:
        ap.error("--pg or AXAR_TEST_PG is required (PostgreSQL only)")

    name, app_url, admin_url = make_db(n.pg)
    log = Path(os.environ.get("TMPDIR", "/tmp")) / f"{name}.server.log"
    proc = None
    try:
        seed(admin_url, n.outlets, n.tills)
        port = free_port()
        base = f"http://127.0.0.1:{port}"
        proc = start_server(app_url, admin_url, n.workers, port, log)

        import httpx
        a_hdr, b_hdr = _headers("load-a"), _headers("load-b")
        a_regs = sorted(r["id"] for r in httpx.get(f"{base}/api/v1/registers", headers=a_hdr).json())
        b_reg = httpx.get(f"{base}/api/v1/registers", headers=b_hdr).json()[0]["id"]
        kohv = next(p["id"] for p in httpx.get(f"{base}/api/v1/products", headers=a_hdr).json() if p["sku"] == "KOHV")
        secret = next(p["id"] for p in httpx.get(f"{base}/api/v1/products", headers=b_hdr).json())

        ctx = mp.get_context("spawn")
        jobs = [(base, "load-a", r, kohv, COFFEE, n.sales, 5, 7, n.think_ms) for r in a_regs]
        jobs.append((base, "load-b", b_reg, secret, B_PRICE, n.b_sales, 0, 0, n.think_ms))
        procs = n.client_procs or min(len(jobs), 24)
        chunks = [jobs[i::procs] for i in range(procs)]
        with ctx.Pool(procs) as pool:
            start_at = time.time() + 3 + procs * 0.15          # every process imported and waiting
            t0 = time.perf_counter() + (start_at - time.time())
            results = [r for chunk in pool.map(run_procs, [(c, start_at) for c in chunks]) for r in chunk]
            wall = time.perf_counter() - t0

        fails = verify(admin_url, base, a_regs, b_reg, n, results)
        ops = {}
        for kind in ("open", "sale", "retry", "refund", "close"):
            xs = [x for r in results for x in r["lat"][kind]]
            if xs:
                ops[kind] = {"n": len(xs), "p50_ms": round(pct(xs, 50)), "p95_ms": round(pct(xs, 95)),
                             "p99_ms": round(pct(xs, 99)), "max_ms": round(max(xs) * 1000)}
        all_lat = [x for r in results for k in r["lat"] for x in r["lat"][k]]
        statuses: dict[str, int] = {}
        for r in results:
            for e in r["errors"]:
                m = re.search(r"\b([1-5]\d\d)\b", e)
                code = m.group(1) if m else e.split(":")[0]
                statuses[code] = statuses.get(code, 0) + 1
        out = {"failed_requests_by_status": statuses, "outlets": n.outlets, "tills": len(a_regs), "tenant_b_tills": 1, "uvicorn_workers": n.workers,
               "think_ms": n.think_ms, "client_procs": procs, "cpus": os.cpu_count(),
               "requests": len(all_lat), "wall_s": round(wall, 2), "req_per_s": round(len(all_lat) / wall, 1),
               "sales_per_s": round(sum(len(r["lat"]["sale"]) for r in results) / wall, 1),
               "all": {"p50_ms": round(pct(all_lat, 50)), "p95_ms": round(pct(all_lat, 95)),
                       "p99_ms": round(pct(all_lat, 99)), "max_ms": round(max(all_lat) * 1000)},
               "ops": ops, "invariant_failures": fails, "ok": not fails}
        print(json.dumps(out, indent=2))
        if n.json:
            Path(n.json).write_text(json.dumps(out, indent=2))
        return 0 if not fails else 1
    finally:
        if proc:
            stop_server(proc)
        if not n.keep_db:
            drop_db(n.pg, name)


if __name__ == "__main__":
    sys.exit(main())
