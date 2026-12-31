"""#60 load test finding (11.12): under overload every database connection is busy.

scripts/load_outlets.py with 100 tills once produced 38 x HTTP 500 after a 30 s wait for a
pooled connection (sqlalchemy TimeoutError), while the till gives up after 8 s. Now:

- the wait is bounded by ``db_pool_timeout_s`` (default 5 s, below the till's 8 s);
- the answer is 503 ``server_busy`` with Retry-After, not an anonymous 500;
- nothing was written (the request never got a connection), and the till's retry with the
  SAME Idempotency-Key creates the sale exactly once.

The pool is really exhausted here (connections checked out), not mocked. SQLite and PostgreSQL.
"""

from __future__ import annotations

import time
import uuid

import pytest
from sqlalchemy import func, select

from axar_pos.config import Settings
from axar_pos.models import Sale


@pytest.fixture
def settings(clock, database_urls) -> Settings:          # overrides conftest: short pool wait
    app_url, admin_url = database_urls
    return Settings(database_url=app_url, admin_database_url=admin_url, demo_identity=True, clock=clock,
                    db_pool_timeout_s=0.3)


def exhaust(engine):
    held = [engine.raw_connection() for _ in range(engine.pool.size() + engine.pool._max_overflow)]
    return held


@pytest.mark.usefixtures("no_gc_pause")
def test_a_sale_with_no_free_connection_is_a_clear_503_and_the_same_key_retry_sells_once(a, app):
    a.open_drawer()
    body = a.sale_body([("KOHV", 2)], 500)
    key = {"Idempotency-Key": str(uuid.uuid4())}

    held = exhaust(app.state.engine)
    try:
        t0 = time.perf_counter()
        r = a.post("/api/v1/sales/cash", body, headers=key)
        waited = time.perf_counter() - t0
    finally:
        for c in held:
            c.close()

    assert r.status_code == 503, r.text
    assert r.json()["error"] == "server_busy" and "sama makset" in r.json()["message"]
    assert r.headers["Retry-After"] == "2"
    assert waited < 3, waited                                   # bounded by db_pool_timeout_s, not 30 s
    with app.state.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(Sale)) == 0          # nothing written

    again = a.post("/api/v1/sales/cash", body, headers=key)                 # the till's retry
    assert again.status_code == 201, again.text
    replay = a.post("/api/v1/sales/cash", body, headers=key)
    assert replay.status_code == 200 and replay.json()["id"] == again.json()["id"]
    with app.state.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(Sale)) == 1
    assert a.drawer()["expected_cents"] == 5000 + 500


def test_reads_get_the_same_answer_and_the_server_recovers(a, app):
    held = exhaust(app.state.engine)
    try:
        r = a.get("/api/v1/products")
    finally:
        for c in held:
            c.close()
    assert r.status_code == 503 and r.json()["error"] == "server_busy"
    assert a.get("/api/v1/products").status_code == 200


def test_pool_timeout_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("AXAR_POS_DB_POOL_TIMEOUT", "1.5")
    assert Settings.from_env().db_pool_timeout_s == 1.5
    monkeypatch.delenv("AXAR_POS_DB_POOL_TIMEOUT")
    assert Settings.from_env().db_pool_timeout_s == 5.0
