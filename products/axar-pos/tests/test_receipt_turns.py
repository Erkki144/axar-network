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
    """While one till waits, another may go past once (it asked earlier), never again and again.
    Counting turns alone would depend on how busy the computer is."""
    factory, tills = app.state.session_factory, 10
    stop, passed, lock = time.monotonic() + 3.0, [[0] * tills for _ in range(tills)], threading.Lock()
    turns, most = [0] * tills, [0] * tills

    def till(i: int) -> None:
        with factory() as s:
            while time.monotonic() < stop:
                with lock:
                    passed[i] = [0] * tills
                _receipt(s)
                with lock:
                    most[i] = max(most[i], *passed[i])
                    for waiting in passed:
                        waiting[i] += 1
                time.sleep(0.01)
                s.commit()
                turns[i] += 1

    threads = [threading.Thread(target=till, args=(i,), daemon=True) for i in range(tills)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(15)
    assert min(turns) > 3 and max(most) <= 2, (turns, most)       # 2: the ask is noted just before it is sent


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
