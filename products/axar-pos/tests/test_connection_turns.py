"""F88: tills that wait for a database connection get it in the order they asked.

SQLAlchemy's own pool wakes a waiter but lets a newcomer take the connection first. With 21 tills on 15
connections one sale waited 5 s and was refused, while the other tills kept selling (CI 25.12)."""

from __future__ import annotations

import sqlite3
import threading
import time

import pytest
from sqlalchemy.exc import TimeoutError as PoolTimeout

from axar_pos.db import _FairPool, make_engine


def _pool(timeout: float = 5.0, size: int = 1, more: int = 1) -> _FairPool:
    return _FairPool(lambda: sqlite3.connect(":memory:", check_same_thread=False),
                     pool_size=size, max_overflow=more, timeout=timeout)


def _until(ready) -> None:
    end = time.monotonic() + 5
    while not ready():
        assert time.monotonic() < end, "nobody came to wait"
        time.sleep(0.002)


def _waiters(pool, n: int, use) -> list[threading.Thread]:
    """n threads that ask one after another, each surely waiting before the next one asks."""
    threads = []
    for i in range(n):
        th = threading.Thread(target=use, args=(i,), daemon=True)
        th.start()
        threads.append(th)
        _until(lambda k=i + 1: len(pool._pool._waiting) == k)
    return threads


@pytest.mark.parametrize("url", ["postgresql+psycopg://u:p@127.0.0.1/x", "sqlite:///never_opened.db"])
def test_the_server_uses_the_fair_pool_also_after_it_is_renewed(url):
    engine = make_engine(url, 5.0)
    assert isinstance(engine.pool, _FairPool) and engine.pool._timeout == 5.0
    engine.dispose()
    assert isinstance(engine.pool, _FairPool) and engine.pool._timeout == 5.0


def test_first_come_first_served_and_whoever_returns_one_goes_to_the_end():
    pool, order = _pool(), []
    held = [pool.connect(), pool.connect()]

    def use(i):
        c = pool.connect()
        order.append(i)
        time.sleep(0.01)
        c.close()

    threads = _waiters(pool, 6, use)
    held.pop().close()
    again = pool.connect()                 # the same thread asks again at once: six others were before it
    order.append("again")
    for th in threads:
        th.join(5)
    assert order == [0, 1, 2, 3, 4, 5, "again"]
    again.close()
    held.pop().close()
    assert pool.checkedout() == 0


def test_nobody_starves_when_more_ask_than_there_are_connections():
    pool, stop = _pool(size=2, more=1), time.monotonic() + 1.0
    turns, longest = [0] * 6, [0.0] * 6

    def till(i):
        while time.monotonic() < stop:
            t0 = time.monotonic()
            c = pool.connect()
            longest[i] = max(longest[i], time.monotonic() - t0)
            time.sleep(0.005)
            c.close()
            turns[i] += 1

    threads = [threading.Thread(target=till, args=(i,), daemon=True) for i in range(6)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(10)
    assert min(turns) * 2 > max(turns), (turns, longest)


def test_one_who_gave_up_does_not_take_the_next_connection_along():
    pool = _pool(timeout=0.1)
    held = [pool.connect(), pool.connect()]
    with pytest.raises(PoolTimeout):
        pool.connect()
    assert not pool._pool._waiting
    held.pop().close()
    c = pool.connect()                     # free again for the next one
    c.close()
    held.pop().close()
    assert pool.checkedout() == 0


def test_an_interrupted_wait_leaves_the_queue_and_loses_no_connection(monkeypatch):
    pool = _pool(timeout=0.5)
    held = [pool.connect(), pool.connect()]

    class Interrupted(threading.Event):
        given_first = False

        def wait(self, timeout=None):
            if self.given_first:
                held.pop().close()         # the connection is handed over in the very moment of the interrupt
            raise KeyboardInterrupt

    for given_first in (False, True):
        Interrupted.given_first = given_first
        with monkeypatch.context() as m:
            m.setattr("axar_pos.db.threading.Event", Interrupted)
            with pytest.raises(KeyboardInterrupt):
                pool.connect()
        assert not pool._pool._waiting
    pool.connect().close()
    held.pop().close()
    assert pool.checkedout() == 0
