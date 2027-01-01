from __future__ import annotations

import sqlite3
import threading
import time
from collections import deque
from datetime import date
from pathlib import Path
from weakref import WeakValueDictionary

from sqlalchemy import column, create_engine, event, inspect, null, select, text
from sqlalchemy import table as sql_table
from sqlalchemy.engine import Engine
from sqlalchemy.exc import TimeoutError as SATimeoutError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import QueuePool, StaticPool
from sqlalchemy.util import queue as sqla_queue

from . import local_key as keys
from .models import Base, DiningTable, Location, Product, Register, TaxRate, Tenant, Warehouse

# Estonian VAT. Standard rate rose 22 % -> 24 % on 2025-07-01.
# Must be re-verified with an accountant before any real use.
EE_TAX_RATES = [
    ("standard", 2200, date(2024, 1, 1), date(2025, 6, 30)),
    ("standard", 2400, date(2025, 7, 1), None),
    ("reduced", 900, date(2024, 1, 1), None),
    ("zero", 0, date(2024, 1, 1), None),
]


SQLITE_WAIT_S = 10.0
_POLL_MS = 8


class _WriterQueue:
    """First come, first served for the threads of this process that want SQLite's
    one write lock. SQLite itself keeps no order: whoever asks at the right moment
    wins, so one till could lose again and again until its 10 s were over (#256 CI).

    The turn covers only the BEGIN. It ends as soon as the lock is ours or refused,
    so a forgotten transaction cannot leave the queue blocked."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._waiting: deque[threading.Event] = deque()   # [0] has the turn

    def enter(self, timeout: float) -> threading.Event:
        me = threading.Event()
        with self._guard:
            self._waiting.append(me)
            if self._waiting[0] is me:
                me.set()
        try:
            if not me.wait(timeout):
                raise SATimeoutError("SQLite is busy: no turn to write in time")
        except BaseException:
            self.leave(me)
            raise
        return me

    def leave(self, me: threading.Event) -> None:
        with self._guard:
            self._waiting.remove(me)
            if self._waiting:
                self._waiting[0].set()


# One queue per database file, shared by every engine of this process (app, worker, setup).
_queues: WeakValueDictionary[str, _WriterQueue] = WeakValueDictionary()
_queues_guard = threading.Lock()


def _writer_queue(database: str | None) -> _WriterQueue:
    if not database or database == ":memory:":
        return _WriterQueue()
    key = str(Path(database).resolve())
    with _queues_guard:
        q = _queues.get(key)
        if q is None:
            q = _queues[key] = _WriterQueue()
        return q


class _FairQueue(sqla_queue.Queue):
    """F88: a returned connection goes straight to whoever has waited longest. SQLAlchemy only wakes a waiter:
    the thread that has just given its connection back asks again, takes it first, and the waiter starts over at
    the end. One of 21 tills on 15 connections could wait until its time was over while the others kept selling."""

    def __init__(self, maxsize: int = 0, use_lifo: bool = False) -> None:
        super().__init__(maxsize, use_lifo)
        self._waiting: deque[tuple[threading.Event, list]] = deque()      # each: "it is yours", [the connection]

    def get(self, block: bool = True, timeout: float | None = None):
        with self.mutex:                                # a free connection lies here only when nobody waits
            if not self._empty():
                return self._get()
            if not block:
                raise sqla_queue.Empty
            me: tuple[threading.Event, list] = (threading.Event(), [])
            self._waiting.append(me)
        try:
            me[0].wait(timeout)
        except BaseException:
            with self.mutex:
                if me[1]:
                    self.put(me[1].pop(), False)
                else:
                    self._waiting.remove(me)
            raise
        with self.mutex:
            if me[1]:                                   # also when it came in the very last moment
                return me[1].pop()
            self._waiting.remove(me)
            raise sqla_queue.Empty

    def put(self, item, block: bool = True, timeout: float | None = None) -> None:
        with self.mutex:
            if self._waiting:
                turn, box = self._waiting.popleft()
                box.append(item)
                turn.set()
            else:
                super().put(item, block, timeout)


class _FairPool(QueuePool):
    _queue_class = _FairQueue


def make_engine(url: str, pool_timeout: float | None = None, local_key: bytes | None = None) -> Engine:
    """``local_key``: the SQLite file is encrypted with it (F204, ``local_key.py``)."""
    kwargs: dict = {}
    file = keys.database_file(url)
    if local_key is not None and file is None:
        raise ValueError("a local key is for a SQLite file; this database would stay unencrypted")
    if file is not None:
        keys.check(file, local_key)
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if local_key is not None:
            kwargs["module"] = keys.driver()
            kwargs["connect_args"]["factory"] = keys.connection_class(local_key)
        if url in ("sqlite://", "sqlite:///:memory:"):
            kwargs["poolclass"] = StaticPool
        else:
            # F68: more connections than the server has request threads (40), so everyone waits in the one
            # fair writer queue below. With the default 15 the 16th till was refused after pool_timeout.
            kwargs["max_overflow"] = 45
    if "poolclass" not in kwargs:
        kwargs["poolclass"] = _FairPool
        if pool_timeout is not None:
            kwargs["pool_timeout"] = pool_timeout     # wait for a free connection, then TimeoutError
    engine = create_engine(url, **kwargs)

    if url.startswith("sqlite"):
        # pysqlite's implicit BEGIN is DEFERRED: two transactions can both read
        # "drawer open" and then race to upgrade to a write lock (SQLITE_BUSY /
        # lost update). We take over transaction control and start every
        # transaction with BEGIN IMMEDIATE so writers are serialized from
        # their first read. Correctness does NOT rely on this alone: the sale
        # path also uses a conditional UPDATE ... WHERE status='open', which is
        # what protects PostgreSQL (row lock + READ COMMITTED re-check).

        @event.listens_for(engine, "connect")
        def _sqlite_connect(dbapi_conn, _rec):
            dbapi_conn.isolation_level = None  # disable pysqlite's own BEGIN
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute(f"PRAGMA busy_timeout={int(SQLITE_WAIT_S * 1000)}")
            cur.close()
            # SQLite's own lower() knows only a-z: on a local server a search for "Õun" found nothing (F101)
            dbapi_conn.create_function("lower", 1, lambda x: x.lower() if isinstance(x, str) else x, deterministic=True)

        queue = _writer_queue(engine.url.database)

        @event.listens_for(engine, "begin")
        def _sqlite_begin(conn):
            """Wait for our turn, then for whoever holds the lock now (perhaps another
            process): together at most SQLITE_WAIT_S. Nothing is written yet, so a
            timeout is the same "busy, try again" (503) as a full connection pool."""
            end = time.monotonic() + SQLITE_WAIT_S
            turn = queue.enter(SQLITE_WAIT_S)
            cur = conn.connection.driver_connection.cursor()
            try:
                while True:
                    left = end - time.monotonic()
                    # Short waits: SQLite sleeps longer and longer (up to 0.1 s) between its own tries.
                    cur.execute(f"PRAGMA busy_timeout={_POLL_MS}")
                    try:
                        cur.execute("BEGIN IMMEDIATE")
                        return
                    except engine.dialect.dbapi.OperationalError as e:      # SQLCipher has classes of its own
                        if (e.sqlite_errorcode & 0xFF) != sqlite3.SQLITE_BUSY:
                            raise
                        if left <= 0:
                            raise SATimeoutError("SQLite is busy: another transaction holds the write lock") from e
            finally:
                cur.execute(f"PRAGMA busy_timeout={int(SQLITE_WAIT_S * 1000)}")
                cur.close()
                queue.leave(turn)

    return engine


MIGRATIONS = Path(__file__).parent / "migrations"


def _refuse_half_upgraded(conn) -> None:
    """F73: a database older than the steps above would open, then fail at the first sale or stock movement.
    Stop before that; the caller's transaction undoes what was begun, so the file stays as it was."""
    found = inspect(conn)
    missing = sorted(f"{t.name}.{c}" for t in Base.metadata.sorted_tables
                     for c in {c.name for c in t.columns} - {c["name"] for c in found.get_columns(t.name)})
    if missing:
        raise RuntimeError("Andmebaas on liiga vanast versioonist ja seda ei saa automaatselt uuendada. Andmed on "
                           "alles ja muutmata; ära kustuta faili. Puudu: " + ", ".join(missing))


def _allow_a_product_on_several_lines(conn) -> None:
    """0054 on SQLite, which cannot drop a rule: the bill lines move, with their ids, into a table
    without "one line per product". Part of the caller's transaction."""
    if any(u["column_names"] == ["order_id", "product_id"] for u in inspect(conn).get_unique_constraints("order_lines")):
        _made_again(conn, "order_lines", "order_lines_before_0054")


def _allow_an_invoice_twice_on_a_sale_line(conn) -> None:
    """0076 on SQLite (F146): the shares of late invoices move into a table that also tells the part."""
    if "part" not in {c["name"] for c in inspect(conn).get_columns("late_cost_shares")}:
        _made_again(conn, "late_cost_shares", "late_cost_shares_before_0076")


def _allow_a_discount_beside_its_invoice(conn) -> None:
    """0081 on SQLite: the shares and the open differences also tell which credit note they come from."""
    for name in ("late_cost_shares", "price_variances"):
        if "credit_id" not in {c["name"] for c in inspect(conn).get_columns(name)}:
            _made_again(conn, name, f"{name}_before_0081")


def _let_the_log_tell_the_whole(conn) -> None:
    """0079 on SQLite (F147): the log moves, with its ids, into a table whose detail has no length."""
    detail = next(c for c in inspect(conn).get_columns("auth_events") if c["name"] == "detail")
    if getattr(detail["type"], "length", None):
        _made_again(conn, "auth_events", "auth_events_before_0079")


def _made_again(conn, name: str, old: str) -> None:
    table, found = Base.metadata.tables[name], inspect(conn)
    cols = [c["name"] for c in found.get_columns(table.name) if c["name"] in table.columns]
    for index in found.get_indexes(table.name):
        conn.exec_driver_sql(f'DROP INDEX "{index["name"]}"')
    conn.exec_driver_sql(f"ALTER TABLE {table.name} RENAME TO {old}")
    table.create(conn)
    # The same column types on both sides, so every value is copied as it is.
    rows = sql_table(old, *(column(c, table.columns[c].type) for c in cols))
    conn.execute(table.insert().from_select(cols, select(rows).order_by(rows.c.id)))
    conn.exec_driver_sql(f"DROP TABLE {old}")


def migrate(engine: Engine) -> None:
    """PostgreSQL: Alembic ``upgrade head`` (owner connection). SQLite (local
    demo, fast tests): ``create_all`` — RLS and grants do not exist there."""
    if engine.dialect.name == "sqlite":
        # create_all only creates missing tables, not new indexes on an
        # existing demo DB. Use one transaction, so an upgrade conflict also
        # rolls back any new schema objects (BEGIN IMMEDIATE in make_engine).
        with engine.begin() as conn:
            had = set(inspect(conn).get_table_names())
            Base.metadata.create_all(conn)
            # New PEOPLE references include tenant_id AND identity; existing SQLite
            # parents need the composite unique indexes, not a row rewrite.
            conn.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS uq_staff_tenant_id ON staff (tenant_id, id)")
            conn.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS uq_location_tenant_id ON locations (tenant_id, id)")
            conn.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS uq_warehouse_tenant_id ON warehouses (tenant_id, id)")
            # SAFE deviation uses the immutable original observation in the same tenant.
            conn.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS uq_safe_observation_scope ON safe_observations (tenant_id, id)")
            # 0080: source archive composite FK needs the same parent key on upgraded SQLite.
            conn.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS uq_supplier_document_tenant_id ON supplier_documents (tenant_id, id)")
            conn.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS uq_people_work_staff_id ON people_work_revisions (tenant_id, staff_id, id)")
            conn.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS uq_devices_tenant_location_id ON devices (tenant_id, location_id, id)")
            if "credential_kind" not in {c["name"] for c in inspect(conn).get_columns("staff")}:
                conn.exec_driver_sql("ALTER TABLE staff ADD COLUMN credential_kind VARCHAR(8) NOT NULL DEFAULT 'admin'")
            if "people_positions" not in had and "people_work_revisions" in had:
                import importlib
                importlib.import_module("axar_pos.migrations.versions.0070_people_positions").backfill(conn)
            # 0063: what stands now is known from now on; how it was before the upgrade is not claimed.
            if "products" in had and "product_stock_settings" not in had:
                conn.exec_driver_sql("""INSERT INTO product_stock_settings (tenant_id, product_id, mode, item_id, since)
                    SELECT tenant_id, id, stock_mode, stock_item_id, strftime('%Y-%m-%d %H:%M:%f000', 'now')
                    FROM products ORDER BY id""")
            if "warehouses" in had and "sales_warehouse_settings" not in had:
                conn.exec_driver_sql("""INSERT INTO sales_warehouse_settings (tenant_id, location_id, warehouse_id, since)
                    SELECT tenant_id, location_id, id, strftime('%Y-%m-%d %H:%M:%f000', 'now')
                    FROM warehouses WHERE is_default ORDER BY id""")
            # 0047 adds a column as well as a table. create_all cannot add
            # columns to an existing inbox. Keep existing accepted/quarantined
            # entries unchanged; their missing original device time stays NULL.
            columns = {c["name"] for c in inspect(conn).get_columns("device_inbox")}
            if "entry_at" not in columns:
                conn.exec_driver_sql("ALTER TABLE device_inbox ADD COLUMN entry_at DATETIME")
            # 0048: refunds made before it keep NULL and go on showing refund_no.
            if "refund_label" not in {c["name"] for c in inspect(conn).get_columns("refunds")}:
                conn.exec_driver_sql("ALTER TABLE refunds ADD COLUMN refund_label VARCHAR(40)")
            # 0049: drafts cancelled before it keep NULL and go on showing their marked number.
            have = {c["name"] for c in inspect(conn).get_columns("supplier_documents")}
            for col, size in (("cancelled_doc_no", 64), ("cancelled_matches_id", 36), ("replaced_by_id", 36)):
                if col not in have:
                    conn.exec_driver_sql(f"ALTER TABLE supplier_documents ADD COLUMN {col} VARCHAR({size})")
            # 0050: lines of a bill that is open during the upgrade keep NULL: the price of the moment.
            have = {c["name"] for c in inspect(conn).get_columns("order_lines")}
            for col, kind in (("held_price_cents", "BIGINT"), ("priced_at", "DATETIME")):
                if col not in have:
                    conn.exec_driver_sql(f"ALTER TABLE order_lines ADD COLUMN {col} {kind}")
            # 0105-0107, 0110, 0112: nothing sold before them had extras, was takeaway, was a guest's own bill or had its guests counted.
            for table, col, kind in (("order_lines", "extras", "TEXT"), ("kitchen_ticket_lines", "extras", "TEXT"),
                                     ("kitchen_ticket_lines", "crossed_at", "DATETIME"),
                                     ("sale_lines", "extra_of", "INTEGER"), ("orders", "away", "BOOLEAN NOT NULL DEFAULT 0"),
                                     ("sales", "away", "BOOLEAN NOT NULL DEFAULT 0"), ("kitchen_tickets", "away", "BOOLEAN NOT NULL DEFAULT 0"),
                                     ("orders", "part_of", "VARCHAR(36) REFERENCES orders(id)"), ("orders", "guests", "INTEGER"),
                                     ("orders", "visit_of", "VARCHAR(36) REFERENCES orders(id)"),
                                     ("locations", "building_id", "INTEGER REFERENCES buildings(id)")):
                if col not in {c["name"] for c in inspect(conn).get_columns(table)}:
                    conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")
                    if col == "part_of":                # from now on one bill per table BESIDE its parts
                        conn.exec_driver_sql("CREATE INDEX ix_orders_part_of ON orders (part_of)")
                        conn.exec_driver_sql("DROP INDEX uq_one_open_order_per_table")
                        conn.exec_driver_sql("CREATE UNIQUE INDEX uq_one_open_order_per_table ON orders (table_id) "
                                             "WHERE status IN ('open', 'partially_paid') AND part_of IS NULL")
                    if col == "visit_of":
                        conn.exec_driver_sql("CREATE INDEX ix_orders_visit_of ON orders (visit_of)")
                        conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_orders_merged_into ON orders (merged_into)")
                        conn.exec_driver_sql("UPDATE orders SET visit_of = part_of WHERE part_of IS NOT NULL")
            # 0055: groups made before it say nothing about VAT or station; new products then get the usual ones.
            have = {c["name"] for c in inspect(conn).get_columns("product_groups")}
            for col, size in (("default_tax", 32), ("default_station", 16)):
                if col not in have:
                    conn.exec_driver_sql(f"ALTER TABLE product_groups ADD COLUMN {col} VARCHAR({size})")
            if "course" not in have:                                # 0109: nobody gave a group a course before it
                conn.exec_driver_sql("ALTER TABLE product_groups ADD COLUMN course INTEGER")
            # 0111: before it nobody limited a product's discounts and no discount had a name.
            for table, col, kind in (("products", "discount_max_pct", "INTEGER"), ("product_groups", "discount_max_pct", "INTEGER"),
                                     ("order_lines", "discount_name", "VARCHAR(40)"), ("sale_lines", "discount_name", "VARCHAR(40)")):
                if col not in {c["name"] for c in inspect(conn).get_columns(table)}:
                    conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")
            # 0113: nothing was sold as a combo before it.
            for table in ("order_lines", "sale_lines", "kitchen_ticket_lines"):
                have = {c["name"] for c in inspect(conn).get_columns(table)}
                for col, kind in (("combo_no", "INTEGER"), ("combo_version_id", "VARCHAR(36)"), ("combo_name", "VARCHAR(60)"),
                                  ("combo_off_cents", "BIGINT")):
                    if col not in have and (col == "combo_name" or table != "kitchen_ticket_lines"):
                        conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")
            _allow_a_product_on_several_lines(conn)
            # 0074: nobody has checked the goods made before it.
            if "allergens" not in {c["name"] for c in inspect(conn).get_columns("items")}:
                conn.exec_driver_sql("ALTER TABLE items ADD COLUMN allergens VARCHAR(200)")
            # 0075: nobody gave a loss before it.
            if "loss_bp" not in {c["name"] for c in inspect(conn).get_columns("recipe_lines")}:
                conn.exec_driver_sql("ALTER TABLE recipe_lines ADD COLUMN loss_bp INTEGER")
            # 0087: counts begun before it keep their one moment (as_of) for every item.
            if "as_you_go" not in {c["name"] for c in inspect(conn).get_columns("stock_counts")}:
                conn.exec_driver_sql("ALTER TABLE stock_counts ADD COLUMN as_you_go BOOLEAN NOT NULL DEFAULT 0")
            if "counted_at" not in {c["name"] for c in inspect(conn).get_columns("stock_count_lines")}:
                conn.exec_driver_sql("ALTER TABLE stock_count_lines ADD COLUMN counted_at DATETIME")
            # 0096: no price went back to the base price before it, and no till had said that it has every price.
            if "follows_base" not in {c["name"] for c in inspect(conn).get_columns("price_versions")}:
                conn.exec_driver_sql("ALTER TABLE price_versions ADD COLUMN follows_base BOOLEAN NOT NULL DEFAULT 0")
            if "goods_at" not in {c["name"] for c in inspect(conn).get_columns("devices")}:
                conn.exec_driver_sql("ALTER TABLE devices ADD COLUMN goods_at DATETIME")
            _allow_an_invoice_twice_on_a_sale_line(conn)
            _allow_a_discount_beside_its_invoice(conn)
            _let_the_log_tell_the_whole(conn)
            # 0077: an invoice made before it is for one delivery note or none.
            if "note_id" not in {c["name"] for c in inspect(conn).get_columns("supplier_document_lines")}:
                conn.exec_driver_sql("ALTER TABLE supplier_document_lines ADD COLUMN note_id VARCHAR(36)")
            # 0065: papers made before it came of no order.
            if "order_id" not in {c["name"] for c in inspect(conn).get_columns("supplier_documents")}:
                conn.exec_driver_sql("ALTER TABLE supplier_documents ADD COLUMN order_id VARCHAR(36)")
                conn.exec_driver_sql("CREATE INDEX ix_supplier_documents_order_id ON supplier_documents (order_id)")

            # 0058: historic receipts without a recorded group remain NULL.
            have = {c["name"] for c in inspect(conn).get_columns("sale_lines")}
            for col, kind in (("reporting_group_path", "TEXT"), ("reporting_group_source", "VARCHAR(8)")):
                if col not in have:
                    conn.exec_driver_sql(f"ALTER TABLE sale_lines ADD COLUMN {col} {kind}")
            # 0059: analytical proof delivery is separate from monetary acknowledgement.
            have = {c["name"] for c in inspect(conn).get_columns("sync_outbox")}
            for col, kind in (("group_proof_status", "VARCHAR(16)"), ("group_proof_next_at", "DATETIME")):
                if col not in have:
                    conn.exec_driver_sql(f"ALTER TABLE sync_outbox ADD COLUMN {col} {kind}")
            conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_sync_outbox_group_proof ON sync_outbox "
                                 "(tenant_id, device_id, group_proof_status, entry_type, seq)")
            # 0060: existing drafts have no proven common source.
            if "source_publication_id" not in {c["name"] for c in inspect(conn).get_columns("menu_drafts")}:
                conn.exec_driver_sql("ALTER TABLE menu_drafts ADD COLUMN source_publication_id INTEGER REFERENCES menu_publications(id)")
            name = "uq_supplier_document_note_link"
            index = next((i for i in inspect(conn).get_indexes("supplier_documents")
                          if i["name"] == name), None)
            if index is not None:
                if (not index["unique"] or index["column_names"] != ["tenant_id", "matches_document_id"]
                        or index.get("dialect_options", {}).get("sqlite_where") is not None):
                    raise RuntimeError("supplier invoice link index is inconsistent; review before starting")
            else:
                duplicates = conn.scalar(text("""SELECT count(*) FROM (
                    SELECT tenant_id, matches_document_id FROM supplier_documents
                    WHERE matches_document_id IS NOT NULL
                    GROUP BY tenant_id, matches_document_id HAVING count(*) > 1
                ) AS duplicate_links"""))
                if duplicates:
                    raise RuntimeError("conflicting supplier invoice links; reconcile the historical documents before upgrading")
                conn.exec_driver_sql("CREATE UNIQUE INDEX uq_supplier_document_note_link "
                                     "ON supplier_documents (tenant_id, matches_document_id)")
            _refuse_half_upgraded(conn)
        return
    if engine.dialect.name != "postgresql":
        Base.metadata.create_all(engine)
        return
    from alembic import command
    from alembic.config import Config

    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
        # A database used on the standalone 0047 draft can report "head"
        # while never having run its now-linked 0046 predecessor. Do not start
        # with missing/incorrect protection, or silently repair live history.
        index = next((i for i in inspect(conn).get_indexes("supplier_documents")
                      if i["name"] == "uq_supplier_document_note_link"), None)
        if (index is None or not index["unique"]
                or index["column_names"] != ["tenant_id", "matches_document_id"]
                or index.get("dialect_options", {}).get("postgresql_where") is not None):
            raise RuntimeError("supplier invoice link index is inconsistent; review before starting")


def verify_pilot_runtime_role(engine: Engine) -> None:
    """Check actual login/effective role, not the spelling of a connection URL.

    Membership checks are intentionally conservative: a login must not be able
    to assume a role that owns the database or application objects, or has
    elevated privileges. Run before migrations/seeding with read-only queries.
    """
    refusal = "refusing to start the pilot profile: runtime database role is privileged"
    with engine.connect() as conn:
        elevated = conn.scalar(text("""
            SELECT EXISTS (
                SELECT 1 FROM pg_roles r
                WHERE (r.rolsuper OR r.rolbypassrls OR r.rolcreaterole OR r.rolcreatedb
                    OR r.rolreplication OR r.rolname IN
                    ('pg_read_all_data', 'pg_write_all_data', 'pg_read_server_files',
                     'pg_write_server_files', 'pg_execute_server_program'))
                AND (pg_has_role(current_user, r.oid, 'MEMBER')
                     OR pg_has_role(session_user, r.oid, 'MEMBER'))
            )
        """))
        owns_objects = conn.scalar(text("""
            SELECT EXISTS (
                SELECT 1 FROM (
                    SELECT datdba AS owner FROM pg_database WHERE datname=current_database()
                    UNION
                    SELECT nspowner FROM pg_namespace
                    WHERE left(nspname, 3) <> 'pg_' AND nspname <> 'information_schema'
                    UNION
                    SELECT c.relowner FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                    WHERE left(n.nspname, 3) <> 'pg_' AND n.nspname <> 'information_schema'
                ) AS owners
                WHERE pg_has_role(current_user, owner, 'MEMBER')
                   OR pg_has_role(session_user, owner, 'MEMBER')
            )
        """))
        if elevated or owns_objects:
            raise RuntimeError(refusal)


def init_db(engine: Engine) -> sessionmaker[Session]:
    """Migrate with the ADMIN (owner) engine and seed reference data."""
    migrate(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory.begin() as s:
        if s.scalar(select(TaxRate.id).limit(1)) is None:
            for cat, bp, start, end in EE_TAX_RATES:
                s.add(TaxRate(category=cat, rate_bp=bp, valid_from=start, valid_to=end))
    return factory


def request_factory(engine: Engine) -> sessionmaker[Session]:
    """Sessions used by API requests. Once ``bind_tenant`` was called, every
    transaction of the session starts with ``SET LOCAL app.tenant_id`` so
    PostgreSQL row-level security confines it to that tenant."""
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    @event.listens_for(factory, "after_begin")
    def _set_tenant(session, _transaction, connection):
        tenant = session.info.get("tenant_id")
        if tenant and connection.dialect.name == "postgresql":
            connection.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tenant})

    return factory


def bind_tenant(s: Session, tenant_id: str) -> None:
    s.info["tenant_id"] = tenant_id
    if s.in_transaction() and s.get_bind().dialect.name == "postgresql":
        s.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tenant_id})


DEMO_TABLES = [(f"L{i:02d}", f"Laud {i:02d}") for i in range(1, 5)] + \
    [(f"T{i:02d}", f"Terrass {i:02d}") for i in range(1, 5)]

# Where each menu category is made: coffee at the bar, food in the kitchen, bottled drinks and goods at the
# counter (no ticket).
# None = handed over at the counter. Written as SQL NULL: a plain None would let the
# column default ("kitchen") fill in.
DEMO_STATIONS = {"Kohv": "bar", "Toit": "kitchen", "Joogid": None, "Muud": None}

DEMO_PRODUCTS = [  # sku, name, price (cents, VAT incl.), tax category, menu category
    ("KOHV", "Kohv", 250, "standard", "Kohv"),
    ("LATTE", "Latte", 380, "standard", "Kohv"),
    ("CAPPU", "Cappuccino", 330, "standard", "Kohv"),
    ("TEE", "Tee", 200, "standard", "Kohv"),
    ("SAIAKE", "Kaneelisaiake", 295, "standard", "Toit"),
    ("CROISSANT", "Võicroissant", 290, "standard", "Toit"),
    ("SUPP", "Päevasupp", 590, "standard", "Toit"),
    ("VOILEIB", "Võileib", 499, "standard", "Toit"),
    ("VESI", "Mineraalvesi 0,5 l", 180, "standard", "Joogid"),
    ("MAHL", "Õunamahl", 271, "standard", "Joogid"),
    ("RAAMAT", "Raamat", 1599, "reduced", "Muud"),
]


def seed_demo(factory: sessionmaker[Session], tenant_id: str = "demo") -> None:
    with factory.begin() as s:
        if s.get(Tenant, tenant_id) is None:
            s.add(Tenant(id=tenant_id, name="Demo kohvik"))
            s.flush()
            loc = Location(tenant_id=tenant_id, code="POOD1", name="Kesklinna kohvik")
            s.add(loc)
            s.flush()
            s.add_all([
                Register(tenant_id=tenant_id, location_id=loc.id, code="KASSA1", name="Kassa 1"),
                Register(tenant_id=tenant_id, location_id=loc.id, code="KASSA2", name="Kassa 2"),
            ])
            s.add_all(DiningTable(tenant_id=tenant_id, location_id=loc.id, code=code, name=name)
                      for code, name in DEMO_TABLES)
            s.add(Warehouse(tenant_id=tenant_id, location_id=loc.id, code="LADU1", name="Kohviku ladu",
                            is_default=True))
            for sku, name, price, cat, menu in DEMO_PRODUCTS:
                s.add(Product(tenant_id=tenant_id, sku=sku, name=name, price_cents=price, tax_category=cat,
                              category=menu, prep_station=DEMO_STATIONS[menu] or null()))
            # open price ("vaba summa"): the cashier types the amount, VAT 24 %
            s.add(Product(tenant_id=tenant_id, sku="VABA24", name="Vaba summa (KM 24%)", price_cents=0,
                          tax_category="standard", category="Muud", kind="open_price", prep_station=null()))
