"""0046 and local SQLite upgrade: enforce the delivery-note claim in the DB."""

import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from axar_pos.db import migrate
from axar_pos.models import StockMovement, SupplierDocument
from test_inventory import inv, deliver, stock_of  # noqa: F401
from test_purchase_cost_evidence import data
from test_migration_late_cost_shares import PG_ONLY, _migrate
from conftest import migration_head

NAME = "uq_supplier_document_note_link"


def indexes(app):
    return {i["name"]: i for i in inspect(app.state.admin_engine).get_indexes("supplier_documents")}


def original(inv):
    note = deliver(inv)
    r = inv["m"].post("/api/v1/inventory/documents", data(inv, note, "INV-ORIGINAL"))
    assert r.status_code == 201, r.text
    return note, r.json()["id"]


def insert_duplicate(app, first):
    # Synthetic direct writer, intentionally bypasses the route-level lock.
    # No production database is used; test owner's session only.
    # Plain SQL: an older schema does not have the columns later migrations add to the model.
    with app.state.session_factory.begin() as s:
        cols = ("tenant_id, supplier_id, doc_type, doc_date, warehouse_id, freight_cents, matches_document_id,"
                " review, created_by, created_at")
        s.execute(text(f"INSERT INTO supplier_documents (id, doc_no, status, {cols}) "
                       f"SELECT 'old-duplicate', 'INV-DUPLICATE', 'draft', {cols} FROM supplier_documents WHERE id = :id"),
                  {"id": first})


def snapshot(app):
    with app.state.session_factory() as s:
        return (list(s.execute(select(SupplierDocument.id, SupplierDocument.doc_no, SupplierDocument.status,
                                     SupplierDocument.matches_document_id).order_by(SupplierDocument.id))),
                list(s.execute(select(StockMovement.id, StockMovement.kind, StockMovement.qty_micro,
                                     StockMovement.value_cents, StockMovement.cogs_cents).order_by(StockMovement.id))))


def remove_synthetic_duplicate(app):
    # Only the test's fabricated row, not a remediation rule.
    with app.state.session_factory.begin() as s:
        s.execute(text("DELETE FROM supplier_documents WHERE id='old-duplicate'"))


def assert_index(app):
    idx = indexes(app)[NAME]
    assert idx["unique"] and idx["column_names"] == ["tenant_id", "matches_document_id"]


def test_database_rejects_second_invoice_even_when_route_is_bypassed(inv, app):
    note, first = original(inv)
    assert_index(app)
    before = snapshot(app)
    with pytest.raises(IntegrityError):
        insert_duplicate(app, first)
    assert snapshot(app) == before
    # NULL is intentionally not unique: independent purchase invoices remain valid.
    for n in (1, 2):
        body = data(inv, None, f"STANDALONE-{n}")
        assert inv["m"].post("/api/v1/inventory/documents", body).status_code == 201
    assert inv["m"].post(f"/api/v1/inventory/documents/{first}/post").status_code == 200
    assert stock_of(inv, inv["potato"])["value_cents"] == 5500


@PG_ONLY
def test_pg_upgrade_and_rollback_preserve_the_database(inv, app, database_urls):
    note, first = original(inv)
    url = database_urls[1]
    old = snapshot(app)
    _, tables = _migrate(url, "0046", down=True)
    version, older = _migrate(url, "0045", down=True)
    assert tables == older
    assert version == "0045" and NAME not in indexes(app)
    assert snapshot(app) == old
    insert_duplicate(app, first)
    conflict_state = snapshot(app)

    with pytest.raises(RuntimeError, match="conflicting supplier invoice links"):
        _migrate(url, "0046")
    # PostgreSQL transaction rolled back the attempted upgrade, including the lock.
    with app.state.admin_engine.connect() as c:
        assert c.scalar(text("SELECT version_num FROM alembic_version")) == "0045"
    assert NAME not in indexes(app)
    assert snapshot(app) == conflict_state

    remove_synthetic_duplicate(app)
    version, upgraded = _migrate(url, "0046")
    assert version == "0046" and upgraded == tables
    assert_index(app)
    assert snapshot(app) == old
    with pytest.raises(IntegrityError):
        insert_duplicate(app, first)
    assert _migrate(url, "head")[0] == migration_head()
    assert snapshot(app) == old
    assert inv["m"].post(f"/api/v1/inventory/documents/{first}/post").status_code == 200
    assert stock_of(inv, inv["potato"])["value_cents"] == 5500


@pytest.mark.skipif(bool(__import__("os").environ.get("AXAR_TEST_PG")), reason="SQLite legacy upgrade")
def test_existing_sqlite_database_refuses_conflicts_then_adds_index(inv, app):
    _, first = original(inv)
    old = snapshot(app)
    with app.state.admin_engine.begin() as c:
        c.exec_driver_sql(f"DROP INDEX {NAME}")
        c.exec_driver_sql("DROP TABLE books_deliveries")  # old SQLite schema also lacked this table
    insert_duplicate(app, first)
    conflict_state = snapshot(app)
    with pytest.raises(RuntimeError, match="conflicting supplier invoice links"):
        migrate(app.state.admin_engine)
    assert NAME not in indexes(app)
    assert "books_deliveries" not in inspect(app.state.admin_engine).get_table_names()
    assert snapshot(app) == conflict_state
    remove_synthetic_duplicate(app)
    migrate(app.state.admin_engine)
    assert "books_deliveries" in inspect(app.state.admin_engine).get_table_names()
    migrate(app.state.admin_engine)  # restart is idempotent
    assert_index(app)
    assert snapshot(app) == old
    with pytest.raises(IntegrityError):
        insert_duplicate(app, first)


@pytest.mark.skipif(bool(__import__("os").environ.get("AXAR_TEST_PG")), reason="SQLite legacy upgrade")
def test_sqlite_wrong_named_index_cannot_masquerade_as_guard(inv, app):
    original(inv)
    with app.state.admin_engine.begin() as c:
        c.exec_driver_sql(f"DROP INDEX {NAME}")
        c.exec_driver_sql(f"CREATE INDEX {NAME} ON supplier_documents(tenant_id, matches_document_id)")
    with pytest.raises(RuntimeError, match="index is inconsistent"):
        migrate(app.state.admin_engine)


@PG_ONLY
def test_standalone_0047_database_cannot_silently_skip_0046(inv, app):
    # Models a disposable database upgraded on the sibling 0047 draft before
    # the 0046 predecessor was linked. Alembic reports head but the index is absent.
    original(inv)
    old = snapshot(app)
    with app.state.admin_engine.begin() as c:
        assert c.scalar(text("SELECT version_num FROM alembic_version")) == migration_head()
        c.exec_driver_sql(f"DROP INDEX {NAME}")
    with pytest.raises(RuntimeError, match="supplier invoice link index"):
        migrate(app.state.admin_engine)
    assert NAME not in indexes(app)
    assert snapshot(app) == old
