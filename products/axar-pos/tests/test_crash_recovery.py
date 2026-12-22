"""CORE protocol P0-1d (issue #60): crash after commit, before publish.

The sale and its event are one transaction (transactional outbox). Publishing is a separate step done by the
consumers (events.run_consumer). These tests kill that step at each point a real process can die and show
that a restarted worker applies every committed event exactly once, and nothing that was not committed.

A crash is simulated with a BaseException (``ProcessDied``): ``except Exception`` handlers do not catch it,
the session is closed without commit, exactly like a killed process (the database rolls the open transaction
back; the lease row stays as the dead worker left it).
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from axar_pos import events, worker
from axar_pos.models import EventConsumer, ExportQueue, InboxEntry, OutboxEvent


class ProcessDied(BaseException):
    pass



@pytest.fixture(autouse=True)
def _coffee_is_sold_at_the_counter(app):
    """These tests count outbox events per sale. Since #68 a sale of an item a station makes
    also writes its kitchen ticket (one more event), so here coffee (and B's item) are counter items."""
    from sqlalchemy import update as _upd
    from axar_pos.models import Product
    with app.state.session_factory() as s:
        s.execute(_upd(Product).where(Product.sku.in_(("KOHV", "B-SECRET"))).values(prep_station=None))
        s.commit()

def exports(app, tenant="t-a"):
    with app.state.session_factory() as s:
        return [(r.event_type, r.recorded_seq) for r in s.scalars(
            select(ExportQueue).where(ExportQueue.tenant_id == tenant).order_by(ExportQueue.recorded_seq))]


def sale_events(app, tenant="t-a"):
    with app.state.session_factory() as s:
        return s.scalar(select(func.count(OutboxEvent.id)).where(
            OutboxEvent.tenant_id == tenant, OutboxEvent.type == "pos.sale.completed"))


def books(app, clock, w):
    return events.run_consumer(app.state.request_factory, "books.export", "t-a", worker=w, now=clock())


def test_committed_sale_is_published_after_the_worker_was_down(a, app, settings):
    a.open_drawer()
    assert a.sell([("KOHV", 1)], 250).status_code == 201      # committed; no worker has run (process was down)
    assert sale_events(app) == 1 and exports(app) == []
    worker.run_once(app.state.request_factory, settings, "w-restarted")
    worker.run_once(app.state.request_factory, settings, "w-again")
    assert exports(app) == [("pos.sale.completed", 2)]


def test_lost_response_after_commit_never_sells_twice(a, app):
    a.open_drawer()
    first = a.sell([("KOHV", 1)], 250, key="till-retry-0001")    # committed; the till never saw the answer
    again = a.sell([("KOHV", 1)], 250, key="till-retry-0001")    # it retries with the same key
    assert first.status_code == 201 and again.status_code in (200, 201)
    assert again.json()["id"] == first.json()["id"] and sale_events(app) == 1


def test_worker_dies_after_the_effect_before_its_commit(a, app, clock, monkeypatch):
    a.open_drawer()
    a.sell([("KOHV", 1)], 250)
    real = events.CONSUMERS["books.export"]

    def dies_after_effect(s, ev):
        real(s, ev)
        s.flush()                       # the export row is written in the open transaction...
        raise ProcessDied()             # ...and the process is killed before commit

    monkeypatch.setitem(events.CONSUMERS, "books.export", dies_after_effect)
    with pytest.raises(ProcessDied):
        books(app, clock, "w-dead")
    assert exports(app) == []                                    # nothing half-applied survived
    with app.state.session_factory() as s:
        c = s.get(EventConsumer, ("books.export", "t-a"))
        assert c.lease_owner == "w-dead" and c.cursor == 0       # the dead worker still holds the lease
        assert s.scalar(select(func.count()).select_from(InboxEntry)) == 0

    monkeypatch.setitem(events.CONSUMERS, "books.export", real)
    assert books(app, clock, "w2").not_leased                    # nobody steals a live lease
    clock.at += events.LEASE + timedelta(seconds=1)              # the dead worker's lease runs out
    res = books(app, clock, "w2")
    assert res.processed == 2 and not res.lease_lost             # drawer.opened + the sale
    assert exports(app) == [("pos.sale.completed", 2)]
    assert books(app, clock, "w3").processed == 0                # and never again
    assert exports(app) == [("pos.sale.completed", 2)]


def test_worker_dies_while_moving_the_cursor(a, app, clock, monkeypatch):
    a.open_drawer()
    a.sell([("KOHV", 1)], 250)
    real_advance = events._advance
    calls = {"n": 0}

    def dies_on_second(*args, **kw):
        calls["n"] += 1
        if calls["n"] == 2:             # first event done and committed; dies on the sale
            raise ProcessDied()
        return real_advance(*args, **kw)

    monkeypatch.setattr(events, "_advance", dies_on_second)
    with pytest.raises(ProcessDied):
        books(app, clock, "w-dead")
    monkeypatch.setattr(events, "_advance", real_advance)
    with app.state.session_factory() as s:
        assert s.get(EventConsumer, ("books.export", "t-a")).cursor == 1
    assert exports(app) == []
    clock.at += events.LEASE + timedelta(seconds=1)
    assert books(app, clock, "w2").processed == 1
    assert exports(app) == [("pos.sale.completed", 2)]


def test_parallel_restart_after_a_crash_applies_once(a, b, app, settings, clock, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    a.open_drawer(); b.open_drawer()
    a.sell([("KOHV", 1)], 250)
    b.sell([("B-SECRET", 1)], 1000)
    real = events.CONSUMERS["books.export"]

    def dies(s, ev):
        real(s, ev)
        s.flush()
        raise ProcessDied()

    monkeypatch.setitem(events.CONSUMERS, "books.export", dies)
    with pytest.raises(ProcessDied):
        books(app, clock, "w-dead")
    monkeypatch.setitem(events.CONSUMERS, "books.export", real)
    clock.at += events.LEASE + timedelta(seconds=1)
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda i: worker.run_once(app.state.request_factory, settings, f"w{i}"), range(3)))
    assert exports(app) == [("pos.sale.completed", 2)]
    assert exports(app, "t-b") == [("pos.sale.completed", 2)]
