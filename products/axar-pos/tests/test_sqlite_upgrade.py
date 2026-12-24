"""F73: a till's database made by an older release becomes exactly what a new one is, or the start is refused."""
import hashlib
import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import inspect

from axar_pos import db

OLDEST = Path(__file__).parent / "data" / "sqlite_schema_0042.sql"


def shape(engine):
    """Every table with its columns (type, may be empty), indexes, unique and check rules, and links."""
    i = inspect(engine)
    return {t: {"columns": {c["name"]: (str(c["type"]), c["nullable"]) for c in i.get_columns(t)},
                "indexes": {(x["name"], bool(x["unique"]), tuple(x["column_names"])) for x in i.get_indexes(t)},
                "uniques": {tuple(u["column_names"]) for u in i.get_unique_constraints(t)},
                "checks": {c["sqltext"] for c in i.get_check_constraints(t)},
                "links": {(tuple(f["constrained_columns"]), f["referred_table"]) for f in i.get_foreign_keys(t)}} for t in i.get_table_names()}


def database(path, change=""):
    c = sqlite3.connect(path)
    c.executescript(OLDEST.read_text() + change)
    c.execute("INSERT INTO tenants (id, name) VALUES ('t-a', 'Vana kohvik')")
    c.commit()
    c.close()
    return db.make_engine(f"sqlite:///{path}")


def test_the_oldest_supported_database_becomes_exactly_a_new_one(tmp_path):
    """A new column, index or rule without its upgrade step fails HERE: add the step to ``db.migrate``."""
    new = db.make_engine(f"sqlite:///{tmp_path / 'new.db'}")
    db.migrate(new)
    old = database(tmp_path / "old.db")
    assert shape(old) != shape(new)                 # there is something to upgrade
    db.migrate(old)
    want, got = shape(new), shape(old)
    assert {t: got.get(t) for t in want if got.get(t) != want[t]} == {}
    db.migrate(old)                                 # every start runs it again
    assert shape(old) == want
    with old.connect() as c:
        assert c.exec_driver_sql("SELECT name FROM tenants").scalar_one() == "Vana kohvik"


def test_a_database_it_cannot_upgrade_is_refused_and_left_as_it_was(tmp_path):
    path = tmp_path / "older.db"
    engine = database(path, "ALTER TABLE refunds DROP COLUMN card_refund_cents;")
    before = shape(engine)
    engine.dispose()
    was = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(RuntimeError, match=r"ära kustuta faili.*refunds\.card_refund_cents"):
        db.init_db(engine)
    assert shape(engine) == before
    engine.dispose()
    assert hashlib.sha256(path.read_bytes()).hexdigest() == was
