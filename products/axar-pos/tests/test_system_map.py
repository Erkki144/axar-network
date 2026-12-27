"""The measured map (scripts/system_map.py) may only call a write a write once it is committed
(AION review of #186). SQLite and PostgreSQL."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from sqlalchemy import select, text, update

from axar_pos.events import emit, run_consumer
from axar_pos.models import EventConsumer, Item, OutboxEvent

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from system_map import Recorder  # noqa: E402

KEY = "CONSUMER probe < drawer.opened"


@pytest.fixture
def rec(app):
    r = Recorder()
    r.attach(app.state.engine)
    return r


def call(rec, app, key, sql):
    c, token = rec.start(key)
    try:
        with app.state.engine.begin() as conn:
            if conn.dialect.name == "postgresql":
                conn.execute(text("SELECT set_config('app.tenant_id', 't-a', true)"))
            conn.execute(text(sql))
    finally:
        rec.current.reset(token)
    return c


def test_share_counts_calls_not_the_most_frequent_statement(app, rec):
    add = "INSERT INTO items (tenant_id, sku, name, kind, uom, active) VALUES ('t-a', 'X', 'X', 'ingredient', 'kg', true)"
    call(rec, app, "A", add)                                               # one call only inserts ...
    call(rec, app, "A", "UPDATE items SET name = 'Y' WHERE sku = 'X'")     # ... the next only updates
    call(rec, app, "A", "UPDATE items SET name = 'Y' WHERE sku = 'none'")  # and one touches no row
    a = rec.summary()["A"]
    assert (a["calls"], a["tables"]["items"], a["ops"]["items"]) == (3, 2, {"+", "~"})


def _drawer_event(a, app):
    a.open_drawer(5000)


def _effect(s, ev):
    s.add(Item(tenant_id=ev.tenant_id, sku="PROBE", name="Probe", kind="ingredient", uom="kg"))
    emit(s, tenant_id=ev.tenant_id, type="probe.done", payload={}, aggregate_type="probe", aggregate_id="1", aggregate_version=1,
         now=ev.occurred_at)
    s.flush()


def _left(app):
    with app.state.session_factory() as s:
        return (len(s.scalars(select(Item.id).where(Item.sku == "PROBE")).all()),
                len(s.scalars(select(OutboxEvent.id).where(OutboxEvent.type == "probe.done")).all()))


def _run(rec, app, settings, fn):
    return run_consumer(app.state.request_factory, "probe", "t-a", worker="w", now=settings.clock(),
                        handler=rec.consumer("probe", fn))


def test_a_handler_that_fails_after_writing_is_an_attempt_and_its_retry_counts_once(a, app, settings, clock, rec):
    _drawer_event(a, app)

    def fails(s, ev):
        _effect(s, ev)
        raise RuntimeError("died after the effect")

    assert _run(rec, app, settings, fails).failed
    assert _left(app) == (0, 0)
    got = rec.summary()[KEY]
    assert (got["calls"], dict(got["tables"]), got["rolled_back"]["items"]) == (0, {}, 1)

    clock.at = clock.at.replace(hour=clock.at.hour + 2)                    # past the back-off
    assert _run(rec, app, settings, _effect).processed >= 1
    assert _left(app)[0] == 1
    got = rec.summary()[KEY]
    assert (got["calls"], got["tables"]["items"], got["rolled_back"]["items"]) == (1, 1, 1)
    # written before and after the handler, in the same transaction
    assert {t: got["tables"][t] for t in ("event_inbox", "outbox_events", "event_consumers")} == {
        "event_inbox": 1, "outbox_events": 1, "event_consumers": 1}


def test_a_lost_lease_rolls_the_effect_back_and_the_map_says_so(a, app, settings, rec):
    _drawer_event(a, app)

    def loses_the_lease(s, ev):
        _effect(s, ev)
        s.execute(update(EventConsumer).where(EventConsumer.name == "probe")
                  .values(fencing_token=EventConsumer.fencing_token + 1).execution_options(synchronize_session=False))

    assert _run(rec, app, settings, loses_the_lease).lease_lost
    assert _left(app) == (0, 0)
    got = rec.summary()[KEY]
    assert (got["calls"], dict(got["tables"]), got["rolled_back"]["items"]) == (0, {}, 1)
    assert got["events"] == set()


def test_an_undone_savepoint_is_not_a_write(app, rec):
    c, token = rec.start("S")
    with app.state.request_factory() as s:
        from axar_pos.db import bind_tenant
        bind_tenant(s, "t-a")
        s.add(Item(tenant_id="t-a", sku="KEEP", name="K", kind="ingredient", uom="kg"))
        s.flush()
        sp = s.begin_nested()
        s.execute(text("INSERT INTO suppliers (tenant_id, code, name) VALUES ('t-a', 'S', 'S')"))
        sp.rollback()
        s.commit()
    rec.current.reset(token)
    assert (c.committed, c.rolled_back) == ({("INSERT", "items")}, {("INSERT", "suppliers")})
