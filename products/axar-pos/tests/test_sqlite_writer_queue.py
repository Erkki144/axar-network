"""#256 CI finding (23.12): `database is locked` after 10 s, although the median wait was 0.04 s.

SQLite lets one transaction write at a time and keeps no order among those who wait, so on a
till's own server one device could lose to the others again and again. Now the threads of one
server take turns in the order they came, and a wait that really runs out is a clear 503.
SQLite only; PostgreSQL has its own row locks and queue."""

import sqlite3
import threading
import time
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import TimeoutError as SATimeoutError

from axar_pos import db
from axar_pos.models import Sale


def engine_for(path):
    return db.make_engine(f"sqlite:///{path}")


def waiting(engine, n, timeout=5):
    """Until n transactions of this process stand in the queue."""
    end = time.monotonic() + timeout
    while len(db._writer_queue(engine.url.database)._waiting) != n:
        assert time.monotonic() < end, "the queue never got there"
        time.sleep(0.005)


def test_writers_get_the_lock_in_the_order_they_came(tmp_path):
    """Six wait behind one, on two engines of the same file (the app and its worker)."""
    engines = [engine_for(tmp_path / "x.db"), engine_for(tmp_path / "x.db")]
    got, threads = [], []

    def write(i):
        with engines[i % 2].begin():
            got.append(i)
            time.sleep(0.02)

    with engines[0].begin():
        for i in range(6):
            threads.append(threading.Thread(target=write, args=(i,)))
            threads[-1].start()
            waiting(engines[0], i + 1)
    for t in threads:
        t.join(10)
    assert got == [0, 1, 2, 3, 4, 5]
    waiting(engines[0], 0)


def test_forty_requests_outwait_one_slow_write(tmp_path):
    """F68 (#288 CI): one write stood still; the first 15 tills could wait 10 s, the others were
    refused after the connection pool's 5 s. The server runs at most 40 requests at once."""
    e = db.make_engine(f"sqlite:///{tmp_path / 'x.db'}", 0.2)
    done, refused = [], []

    def write():
        try:
            with e.begin():
                done.append(1)
        except SATimeoutError as err:
            refused.append(str(err))

    with e.begin():
        threads = [threading.Thread(target=write) for _ in range(40)]
        [t.start() for t in threads]
        time.sleep(0.6)                                      # longer than the pool would have let them wait
    [t.join(10) for t in threads]
    assert (len(done), refused) == (40, [])


@pytest.mark.usefixtures("no_gc_pause")
def test_whoever_gives_up_does_not_stop_the_others(tmp_path, monkeypatch):
    e = engine_for(tmp_path / "x.db")
    monkeypatch.setattr(db, "SQLITE_WAIT_S", 0.4)
    gave_up = []

    def write():
        try:
            with e.begin():
                pass
        except SATimeoutError:
            gave_up.append(1)

    with e.begin():                                          # both the first in the queue and those behind it
        threads = [threading.Thread(target=write) for _ in range(3)]
        t0 = time.monotonic()
        [t.start() for t in threads]
        [t.join(5) for t in threads]
        assert time.monotonic() - t0 < 2
    assert gave_up == [1, 1, 1]
    with e.begin() as c:                                     # and the connections are clean again
        assert c.exec_driver_sql("PRAGMA busy_timeout").scalar() == 400


def test_an_error_that_is_not_a_busy_lock_is_not_called_busy(tmp_path):
    e = engine_for(tmp_path / "x.db")
    with e.connect() as c:
        c.connection.driver_connection.execute("BEGIN")
        with pytest.raises(sqlite3.OperationalError, match="within a transaction"):
            c.begin()
        c.connection.driver_connection.execute("ROLLBACK")
    waiting(e, 0)
    with e.begin():
        pass


def test_a_sale_while_another_process_writes_is_a_503_and_the_retry_sells_once(a, app, monkeypatch):
    if app.state.engine.dialect.name != "sqlite":
        pytest.skip("SQLite only")
    a.open_drawer()
    body, key = a.sale_body([("KOHV", 2)], 500), {"Idempotency-Key": str(uuid.uuid4())}
    monkeypatch.setattr(db, "SQLITE_WAIT_S", 0.3)
    other = sqlite3.connect(app.state.engine.url.database, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    try:
        r = a.post("/api/v1/sales/cash", body, headers=key)
    finally:
        other.execute("ROLLBACK")
        other.close()
    assert (r.status_code, r.json()["error"], r.headers["Retry-After"]) == (503, "server_busy", "2")
    first, again = (a.post("/api/v1/sales/cash", body, headers=key) for _ in range(2))
    assert (first.status_code, again.status_code) == (201, 200), (first.text, again.text)
    with app.state.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(Sale)) == 1
