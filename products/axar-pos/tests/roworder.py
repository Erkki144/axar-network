"""Rows a query does not order come back in any order. SQLite can return them reversed, so a test, or the
code under it, that quietly takes "the first one" gives another answer and fails here, not at a customer."""
from sqlalchemy import event
from sqlalchemy.engine import Engine

_WRITTEN = ("opened_at", "received_at", "occurred_at", "created_at", "sequence_no", "seq", "recorded_seq",
            "aggregate_version", "receipt_no", "refund_no")


@event.listens_for(Engine, "connect")
def _reverse_unordered(dbapi_conn, _rec):
    if "sqlite" in type(dbapi_conn).__module__:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA reverse_unordered_selects=ON")
        cur.close()


def as_written(model):
    """ORDER BY columns that give a model's rows in the order they were written."""
    cols = model.__table__.c
    return [cols[n] for n in _WRITTEN if n in cols] + list(model.__table__.primary_key)
