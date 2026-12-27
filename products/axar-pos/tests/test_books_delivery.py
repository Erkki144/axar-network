"""Issue #4: prove recovery against the real worker queue and a fake provider."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier

import pytest
from sqlalchemy import select, update

from axar_pos import books_delivery, reconcile, worker
from axar_pos.books_readback import Candidate, Readback
from axar_pos.db import make_engine, request_factory
from axar_pos.models import BooksDelivery, ExportQueue
from test_books_readback import A, LocalProvider


@pytest.fixture
def queued(a, app, settings, clock):
    a.open_drawer()
    for _ in range(2):
        assert a.sell([("KOHV", 8)], 2000).status_code == 201
    worker.run_once(app.state.request_factory, settings, "accounting-test")
    with app.state.session_factory() as s:
        rows = list(s.scalars(select(ExportQueue).order_by(ExportQueue.recorded_seq)))
        assert len(rows) == 2 and all(r.status == "pending" for r in rows)
    first, second = rows
    return first, second, replace(A, business_date=clock().date())


def test_crash_after_provider_commit_and_readback_are_durable(queued, clock, settings, tmp_path, app):
    first, second, model = queued
    f = app.state.request_factory
    a = books_delivery.freeze(f, "t-a", first.event_id, "fake", model)
    b = books_delivery.freeze(f, "t-a", second.event_id, "fake", replace(model, outlet="B"))
    assert a.reference != b.reference
    assert a.reference == f"AXAR:{first.event_id}"
    assert books_delivery.freeze(f, "t-a", first.event_id, "fake", model) == a
    with pytest.raises(ValueError, match="already frozen"):
        books_delivery.freeze(f, "t-a", first.event_id, "fake", replace(model, outlet="C"))
    with pytest.raises(ValueError, match="already frozen"):
        books_delivery.freeze(f, "t-a", first.event_id, "other-fake", model)
    path = tmp_path / "provider.db"
    with pytest.raises(TimeoutError):
        LocalProvider(path).write(a, lose_reply=True)
    LocalProvider(path).write(b)

    # New engine/connection and new provider object, no in-memory state reused.
    engine = make_engine(settings.database_url)
    try:
        reopened = request_factory(engine)
        pa, pb = LocalProvider(path).read()
        def recover(candidates, complete=True, tenant="t-a"):
            def lookup(provider, company, reference):
                assert (provider, company, reference) == ("fake", model.company, a.reference)
                return candidates, complete
            return books_delivery.recover(reopened, tenant, first.event_id, lookup, now=clock())
        assert recover([pb]) == Readback("unknown")
        assert recover([pa], False) == Readback("unknown")
        assert recover([pa], tenant="t-b") == Readback("unknown")

        def unavailable(*_):
            raise TimeoutError("lookup lost")
        assert books_delivery.recover(reopened, "t-a", first.event_id, unavailable, now=clock()) == Readback("unknown")
        assert recover([pa, pb]) == Readback("verified", pa.receipt_id)
        # Once the proof commits, restart again; even provider unavailability
        # should not undo the prior verification or cause any call.
        engine.dispose()
        def never_lookup(*_):
            pytest.fail("already confirmed; no provider contact required")
        for _ in range(3):
            assert books_delivery.recover(reopened, "t-a", first.event_id, never_lookup, now=clock()) == (
                Readback("verified", pa.receipt_id))
        assert LocalProvider(path).read() == [pa, pb]
        with app.state.session_factory() as s:
            row = s.get(ExportQueue, first.id)
            proof = s.get(BooksDelivery, first.id)
            assert (row.status, row.receipt_id, row.payload) == ("acknowledged", pa.receipt_id, first.payload)
            assert (proof.verified_at, proof.source_hash) == (clock(), first.payload_hash)
            assert s.get(ExportQueue, second.id).status == "pending"
            assert not reconcile._books_export(s, "t-a").problems
    finally:
        engine.dispose()


def test_only_one_export_can_commit_the_same_receipt(queued, app, clock):
    first, second, model = queued
    f = app.state.request_factory
    a = books_delivery.freeze(f, "t-a", first.event_id, "fake", model)
    b = books_delivery.freeze(f, "t-a", second.event_id, "fake", model)
    barrier = Barrier(2)

    def verify(pair):
        row, expected = pair
        def lookup(*_):
            barrier.wait(timeout=10)
            return [Candidate("duplicate-provider-receipt", expected)], True
        return books_delivery.recover(f, "t-a", row.event_id, lookup, now=clock())

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(verify, [(first, a), (second, b)]))
    assert sorted(r.status for r in results) == ["unknown", "verified"]
    with app.state.session_factory() as s:
        rows = list(s.scalars(select(ExportQueue).order_by(ExportQueue.id)))
        proofs = list(s.scalars(select(BooksDelivery).order_by(BooksDelivery.export_id)))
        assert sorted((r.status, r.receipt_id) for r in rows) == [
            ("acknowledged", "duplicate-provider-receipt"), ("pending", None)]
        assert [p.receipt_id for p in proofs] == [r.receipt_id for r in rows]


def test_bare_ack_is_not_accounting_proof(queued, app, clock):
    first, _, model = queued
    f = app.state.request_factory
    books_delivery.freeze(f, "t-a", first.event_id, "fake", model)
    with app.state.session_factory.begin() as s:
        s.execute(update(ExportQueue).where(ExportQueue.id == first.id).values(
            status="acknowledged", receipt_id="not-verified"))
    assert books_delivery.recover(f, "t-a", first.event_id, lambda *_: pytest.fail("not pending"),
                                  now=clock()) == Readback("unknown")
    with app.state.session_factory() as s:
        assert {p["reason"] for p in reconcile._books_export(s, "t-a").problems} == {
            "acknowledged without matching stored proof"}


def test_local_status_write_rolls_back_receipt_too(queued, app, clock, settings):
    from sqlalchemy import event

    first, _, model = queued
    f = app.state.request_factory
    plan = books_delivery.freeze(f, "t-a", first.event_id, "fake", model)
    lookup = lambda *_: ([Candidate("correct-receipt", plan)], True)
    engine = make_engine(settings.database_url)
    try:
        @event.listens_for(engine, "before_cursor_execute")
        def stop_after_receipt(conn, cursor, statement, params, context, many):
            if statement.startswith("UPDATE export_queue "):
                raise RuntimeError("interrupted before queue update")

        with pytest.raises(RuntimeError, match="interrupted"):
            books_delivery.recover(request_factory(engine), "t-a", first.event_id, lookup, now=clock())
        with app.state.session_factory() as s:
            row = s.get(ExportQueue, first.id)
            proof = s.get(BooksDelivery, first.id)
            assert (row.status, row.receipt_id, proof.receipt_id, proof.verified_at) == ("pending", None, None, None)
        assert books_delivery.recover(f, "t-a", first.event_id, lookup, now=clock()) == (
            Readback("verified", "correct-receipt"))
    finally:
        engine.dispose()


def test_reconciliation_checks_frozen_plan_before_acceptance(queued, app):
    first, _, model = queued
    books_delivery.freeze(app.state.request_factory, "t-a", first.event_id, "fake", model)
    with app.state.session_factory.begin() as s:
        s.execute(update(BooksDelivery).where(BooksDelivery.export_id == first.id).values(source_hash="changed"))
        assert {p["reason"] for p in reconcile._books_export(s, "t-a").problems} == {
            "accounting plan without matching source export"}
