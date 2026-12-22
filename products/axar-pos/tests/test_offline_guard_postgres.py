"""O1c: clock watermark checks must serialize on the same row as contact.

A real PostgreSQL row lock is required; SQLite serializes writers differently.
No business data or network services are used.
"""
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from axar_pos import offline
from axar_pos.db import bind_tenant
from axar_pos.models import EdgeSyncState

DEVICE = "watermark-test"


def _seed(app, clock):
    if app.state.engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL row-lock regression")
    with app.state.session_factory() as s:
        bind_tenant(s, "t-a")
        offline.record_contact(s, tenant_id="t-a", device_id=DEVICE, now=clock(), limit_hours=72)
    return SimpleNamespace(edge_device_id=DEVICE, demo_identity=True)     # no permission snapshot: not the subject here


def test_second_guard_waits_for_first_then_refuses_stale_clock(app, clock):
    cfg = _seed(app, clock)
    newer = clock() + timedelta(hours=10)
    older = clock() + timedelta(hours=1)
    with app.state.session_factory() as a, app.state.session_factory() as b:
        bind_tenant(a, "t-a")
        bind_tenant(b, "t-a")
        offline.guard(a, cfg, "t-a", newer, staff_id="kassa1")
        # No sleep or thread scheduling assumption: the first transaction is
        # deliberately held open and PostgreSQL itself enforces a short wait.
        b.execute(text("SET LOCAL lock_timeout = '500ms'"))
        with pytest.raises(OperationalError) as err:
            offline.guard(b, cfg, "t-a", older, staff_id="kassa1")
        assert getattr(err.value.orig, "sqlstate", None) == "55P03"
        b.rollback()
        a.commit()
    with app.state.session_factory() as s:
        bind_tenant(s, "t-a")
        with pytest.raises(offline.ClockMovedBack):
            offline.guard(s, cfg, "t-a", older, staff_id="kassa1")
        s.rollback()
        bind_tenant(s, "t-a")
        assert s.get(EdgeSyncState, ("t-a", DEVICE)).max_seen_at == newer


def test_guard_refreshes_preloaded_watermark_after_parallel_commit(app, clock):
    cfg = _seed(app, clock)
    newer = clock() + timedelta(hours=10)
    older = clock() + timedelta(hours=1)
    with app.state.session_factory() as stale, app.state.session_factory() as fresh:
        bind_tenant(stale, "t-a")
        bind_tenant(fresh, "t-a")
        # Keep a strong reference so the SQLAlchemy identity map retains old values.
        cached = stale.get(EdgeSyncState, ("t-a", DEVICE))
        assert cached.max_seen_at == clock()
        offline.guard(fresh, cfg, "t-a", newer, staff_id="kassa1")
        fresh.commit()
        with pytest.raises(offline.ClockMovedBack):
            offline.guard(stale, cfg, "t-a", older, staff_id="kassa1")
        assert cached.max_seen_at == newer
        stale.rollback()
