"""0045's downgrade must remove the proof and clear only its own ACK."""
from sqlalchemy import text

from axar_pos import books_delivery
from axar_pos.books_readback import Candidate, Readback
from test_books_delivery import queued  # noqa: F401
from test_migration_late_cost_shares import PG_ONLY, _migrate


@PG_ONLY
def test_books_downgrade_reopens_only_proven_books_rows_and_preserves_source(queued, database_urls, app, clock):
    first, second, model = queued
    f = app.state.request_factory
    plan = books_delivery.freeze(f, first.tenant_id, first.event_id, "fake", model)
    verified = books_delivery.recover(f, first.tenant_id, first.event_id,
                                      lambda *_: ([Candidate("test-proof-0045", plan)], True), now=clock())
    assert verified == Readback("verified", "test-proof-0045")
    url = database_urls[1]

    def rows():
        with app.state.session_factory() as s:
            return dict((key, (status, ack, payload)) for key, status, ack, payload in s.execute(text(
                "SELECT id, status, receipt_id, payload FROM export_queue WHERE tenant_id='t-a'"
            )))

    before = rows()
    assert before[first.id][:2] == ("acknowledged", "test-proof-0045")
    _, tables = _migrate(url, "0045", down=True)                # from whatever the head is now
    version, older = _migrate(url, "0044", down=True)
    assert version == "0044" and tables - older == {"books_deliveries"} and not older - tables
    assert rows() == {first.id: ("pending", None, before[first.id][2]), second.id: before[second.id]}
    version, rebuilt = _migrate(url, "0045")
    assert version == "0045" and rebuilt == tables
    with app.state.session_factory() as s:
        assert s.scalar(text("SELECT count(*) FROM books_deliveries")) == 0
    assert rows()[first.id] == ("pending", None, before[first.id][2])
    _migrate(url, "head")
