"""F89: tills get their receipt number in the order they asked for it.

PostgreSQL keeps no order for a counter row that everybody updates: when it is freed, whoever comes by takes
it. Under load one sale waited 5-8 s for its number while other tills went past; a till gives up after 8 s."""

from __future__ import annotations

import os
import threading
import time

import pytest
from sqlalchemy import text

from axar_pos.models import Sale
from axar_pos.services import next_number

pytestmark = pytest.mark.skipif(not os.environ.get("AXAR_TEST_PG"),
                                reason="PostgreSQL only: SQLite has one fair writer queue (test_sqlite_writer_queue)")


def _receipt(s, tenant: str = "t-a") -> int:
    return next_number(s, tenant, "receipt", Sale, Sale.receipt_no)


def _waiting(factory, n: int) -> None:
    end = time.monotonic() + 10
    with factory() as s:
        while s.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                            "AND wait_event_type = 'Lock'")) != n:
            s.rollback()
            assert time.monotonic() < end, f"{n} tills should be waiting"
            time.sleep(0.005)


def test_numbers_follow_the_order_of_asking_and_nobody_goes_past(app):
    factory, got, lock = app.state.session_factory, [], threading.Lock()

    def till(i: int) -> None:
        with factory() as s:
            no = _receipt(s)
            with lock:
                got.append((i, no))
            s.commit()

    threads = []
    with factory() as first:
        start = _receipt(first)
        for i in range(8):
            th = threading.Thread(target=till, args=(i,), daemon=True)
            th.start()
            threads.append(th)
            _waiting(factory, i + 1)
        first.commit()
        till(99)                                    # the first till asks again at once: eight were before it
    for th in threads:
        th.join(10)
    assert got == [(i, start + 1 + i) for i in range(8)] + [(99, start + 9)]


def test_no_till_is_passed_again_and_again(app):
    """Whoever holds the number asks the database who is standing in the queue. A till seen waiting may see
    another go first once (that one was ahead of it), never twice.
    The clock of the till's own thread is not used: a busy computer can stop the thread before the question
    is sent, and then others rightly go first although the queue is in order."""
    factory, tills = app.state.session_factory, 10
    stop, lock = time.monotonic() + 3.0, threading.Lock()
    turns, seen, most, asks = [0] * tills, [0] * tills, [0] * tills, {}

    def till(i: int) -> None:
        with factory() as s:
            while time.monotonic() < stop:
                pid = s.scalar(text("SELECT pg_backend_pid()"))
                with lock:
                    asks[pid] = (i, [0] * tills)        # a new wait: nobody has gone past yet
                _receipt(s)
                queue = s.scalars(text("SELECT DISTINCT pid FROM pg_locks WHERE NOT granted")).all()
                with lock:                              # they cannot get a number before this till commits
                    for waiting, passed in (asks[p] for p in queue if p in asks):
                        passed[i] += 1
                        seen[waiting] += 1
                        most[waiting] = max(most[waiting], passed[i])
                time.sleep(0.01)
                s.commit()
                turns[i] += 1

    threads = [threading.Thread(target=till, args=(i,), daemon=True) for i in range(tills)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(15)
    assert not any(th.is_alive() for th in threads)
    assert min(seen) > 3, seen                          # every till really stood in the queue
    assert min(turns) > 3 and max(most) <= 1, (turns, most)


def test_a_cancelled_sale_gives_its_turn_and_its_number_back(app):
    factory = app.state.session_factory
    with factory() as s:
        no = _receipt(s)
        s.rollback()
    with factory() as s:
        assert _receipt(s) == no
        s.rollback()


def test_another_business_and_another_kind_of_number_do_not_wait(app):
    factory = app.state.session_factory
    with factory() as busy, factory() as other:
        _receipt(busy)
        other.execute(text("SET LOCAL lock_timeout = '2s'"))
        _receipt(other, "t-b")
        next_number(other, "t-a", "refund", Sale, Sale.receipt_no)
        other.rollback()
        busy.rollback()
