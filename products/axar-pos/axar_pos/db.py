from __future__ import annotations

from datetime import date
from pathlib import Path

from sqlalchemy import create_engine, event, inspect, null, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from .models import Base, DiningTable, Location, Product, Register, TaxRate, Tenant, Warehouse

# Estonian VAT. Standard rate rose 22 % -> 24 % on 2025-07-01.
# Must be re-verified with an accountant before any real use.
EE_TAX_RATES = [
    ("standard", 2200, date(2024, 1, 1), date(2025, 6, 30)),
    ("standard", 2400, date(2025, 7, 1), None),
    ("reduced", 900, date(2024, 1, 1), None),
    ("zero", 0, date(2024, 1, 1), None),
]


def make_engine(url: str, pool_timeout: float | None = None) -> Engine:
    kwargs: dict = {}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if url in ("sqlite://", "sqlite:///:memory:"):
            kwargs["poolclass"] = StaticPool
    if pool_timeout is not None and "poolclass" not in kwargs:
        kwargs["pool_timeout"] = pool_timeout     # QueuePool: wait for a free connection, then TimeoutError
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
            cur.execute("PRAGMA busy_timeout=10000")
            cur.close()

        @event.listens_for(engine, "begin")
        def _sqlite_begin(conn):
            conn.exec_driver_sql("BEGIN IMMEDIATE")

    return engine


MIGRATIONS = Path(__file__).parent / "migrations"


def migrate(engine: Engine) -> None:
    """PostgreSQL: Alembic ``upgrade head`` (owner connection). SQLite (local
    demo, fast tests): ``create_all`` — RLS and grants do not exist there."""
    if engine.dialect.name == "sqlite":
        # create_all only creates missing tables, not new indexes on an
        # existing demo DB. Use one transaction, so an upgrade conflict also
        # rolls back any new schema objects (BEGIN IMMEDIATE in make_engine).
        with engine.begin() as conn:
            Base.metadata.create_all(conn)
            # 0047 adds a column as well as a table. create_all cannot add
            # columns to an existing inbox. Keep existing accepted/quarantined
            # entries unchanged; their missing original device time stays NULL.
            columns = {c["name"] for c in inspect(conn).get_columns("device_inbox")}
            if "entry_at" not in columns:
                conn.exec_driver_sql("ALTER TABLE device_inbox ADD COLUMN entry_at DATETIME")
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
