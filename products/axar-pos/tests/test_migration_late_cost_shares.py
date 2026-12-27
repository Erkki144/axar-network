"""PRIME 19.12 05:11 (#198/#201): late_cost_shares must reach a database that is already at 0043.

The table was first added inside revision 0043. A database upgraded to that revision
before the table existed would never get it - Alembic does not re-run an applied revision - and the
first late invoice after a sale would then fail. The table now lives in its own revision 0044.

The test builds exactly that database: real data at 0043 without late_cost_shares, then upgrades to
head and runs the AION case on it (sale -> late invoice -> refund into stock: stock 10 pcs / 20 EUR,
COGS 0) on PostgreSQL 16 (production DB), including RLS and the app role's grants on the new table.
"""

from __future__ import annotations

import os

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from axar_pos.db import MIGRATIONS
from test_late_invoice_refund import INVOICE, NOTE, PCS, doc, effects, k, refund, sell, stock  # noqa: F401


PG_ONLY = pytest.mark.skipif(not os.environ.get("AXAR_TEST_PG"),
                             reason="Alembic runs on PostgreSQL only; SQLite uses create_all (set AXAR_TEST_PG)")


def _migrate(url, rev, down=False):
    eng = create_engine(url)
    try:
        with eng.begin() as c:
            cfg = Config()
            cfg.set_main_option("script_location", str(MIGRATIONS))
            cfg.attributes["connection"] = c
            (command.downgrade if down else command.upgrade)(cfg, rev)
            return c.scalar(text("SELECT version_num FROM alembic_version")), set(inspect(c).get_table_names())
    finally:
        eng.dispose()


def test_revision_0043_is_unchanged_and_late_cost_shares_has_its_own_revision():
    from alembic.script import ScriptDirectory

    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    script = ScriptDirectory.from_config(cfg)
    r43, r44 = script.get_revision("0043"), script.get_revision("0044")
    assert r44.down_revision == "0043"
    assert "late_cost_shares" not in open(r43.path, encoding="utf-8").read().split('"""', 2)[2]
    assert 'create_table(\n        "late_cost_shares"' in open(r44.path, encoding="utf-8").read()


@PG_ONLY
def test_a_database_already_at_0043_gets_the_table_and_the_refund_brings_the_share_back(k, database_urls):
    url = admin_url = database_urls[1]
    note = doc(k, "SL-1", 10 * PCS, NOTE)
    sale = sell(k, 10)                                              # real data before the upgrade

    version, tables = _migrate(url, "0043", down=True)              # the database PRIME described
    assert version == "0043"
    assert "late_cost_shares" not in tables and "price_variances" in tables

    version, tables = _migrate(url, "head")
    assert version != "0043" and "late_cost_shares" in tables

    inv = doc(k, "ARVE-1", 10 * PCS, INVOICE, "invoice", note)      # writes late_cost_shares as the app
    assert stock(k) == (0, 0)
    refund(k, sale, 10)
    assert stock(k) == (10, 2_000)                                  # AION: ladu 10 tk / 20 EUR
    assert effects(k, inv)[1] == 0                                  # COGS 0 EUR after the refund

    eng = create_engine(admin_url)
    try:
        with eng.connect() as c:
            assert c.scalar(text("SELECT relrowsecurity FROM pg_class WHERE relname = 'late_cost_shares'"))
            assert c.scalar(text("SELECT count(*) FROM pg_policies WHERE tablename = 'late_cost_shares' "
                                 "AND policyname = 'tenant_isolation'")) == 1
            grants = {p for (p,) in c.execute(text(
                "SELECT privilege_type FROM information_schema.role_table_grants "
                "WHERE grantee = 'axar_app' AND table_name = 'late_cost_shares'"))}
            assert grants == {"SELECT", "INSERT"}                # append-only for the app
    finally:
        eng.dispose()


@PG_ONLY
def test_downgrade_to_0043_removes_only_late_cost_shares(database_urls, app):
    url = database_urls[1]
    # Verify the exact revision under test. Downgrading straight from head
    # would also (correctly) remove tables added by newer migrations.
    version, before = _migrate(url, "0044", down=True)
    assert version == "0044"
    version, after = _migrate(url, "0043", down=True)
    assert version == "0043" and before - after == {"late_cost_shares"} and not after - before
    version, again = _migrate(url, "0044")
    assert version == "0044" and again == before
    _migrate(url, "head")
