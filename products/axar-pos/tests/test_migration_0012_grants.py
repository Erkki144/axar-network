"""Migration 0012 (#81, AION 05.12): implicit "all registers" becomes explicit
grants without silently expanding or losing anyone's access. PostgreSQL only
(migrations run there; SQLite uses create_all)."""

import os

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from axar_pos.db import MIGRATIONS

pytestmark = pytest.mark.skipif(not os.environ.get("AXAR_TEST_PG"), reason="PostgreSQL only (set AXAR_TEST_PG)")


def _migrate(conn, rev, down=False):
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    cfg.attributes["connection"] = conn
    (command.downgrade if down else command.upgrade)(cfg, rev)


def test_0012_turns_implicit_access_into_explicit_rows_only_for_registers_active_today(database_urls):
    _, admin_url = database_urls
    eng = create_engine(admin_url)
    with eng.begin() as c:
        _migrate(c, "0011")
        c.execute(text("INSERT INTO tenants (id, name) VALUES ('t', 'T'), ('u', 'U')"))
        loc = {}
        for code, tenant in (("L1", "t"), ("L2", "t"), ("U1", "u")):
            loc[code] = c.execute(text("INSERT INTO locations (tenant_id, code, name) VALUES (:t, :c, :c) "
                                       "RETURNING id"), {"t": tenant, "c": code}).scalar_one()
        reg = {}
        for code, l, active in (("A", "L1", True), ("B", "L1", True), ("OLD", "L1", False), ("C", "L2", True),
                                ("U", "U1", True)):
            reg[code] = c.execute(text(
                "INSERT INTO registers (tenant_id, location_id, code, name, active, receipt_floor) "
                "VALUES (:t, :l, :c, :c, :a, 1) RETURNING id"),
                {"t": "u" if code == "U" else "t", "l": loc[l], "c": code, "a": active}).scalar_one()

        def staff(sid, tenant, roles, active=True):
            c.execute(text("INSERT INTO staff (id, tenant_id, display_name, active, failed_pin_attempts, "
                           "failed_login_attempts, created_at) VALUES (:i, :t, :i, :a, 0, 0, now())"),
                      {"i": sid, "t": tenant, "a": active})
            for role, l in roles:
                c.execute(text("INSERT INTO staff_roles (staff_id, tenant_id, role, location_id) "
                               "VALUES (:s, :t, :r, :l)"), {"s": sid, "t": tenant, "r": role, "l": l})

        staff("at-l1", "t", [("cashier", loc["L1"])])                 # implicit: A, B (OLD inactive)
        staff("tenant-wide", "t", [("manager", None)])                # implicit: A, B, C
        staff("explicit", "t", [("cashier", loc["L1"])])              # already limited to A
        c.execute(text("INSERT INTO staff_register_grants (tenant_id, staff_id, register_id, created_by, "
                       "created_at) VALUES ('t', 'explicit', :r, 'office', now())"), {"r": reg["A"]})
        staff("gone", "t", [("cashier", loc["L1"])], active=False)   # deactivated: nothing
        staff("no-role", "t", [])                                     # no role: nothing
        staff("other", "u", [("cashier", loc["U1"])])                 # other tenant: only U

    with eng.begin() as c:
        _migrate(c, "0012")

    def grants(c):
        rows = c.execute(text("SELECT g.staff_id, r.code, g.created_by FROM staff_register_grants g "
                              "JOIN registers r ON r.id = g.register_id ORDER BY 1, 2")).all()
        return [tuple(x) for x in rows]

    with eng.begin() as c:
        assert grants(c) == [
            ("at-l1", "A", "migration-0012"), ("at-l1", "B", "migration-0012"),
            ("explicit", "A", "office"),                                         # untouched, not widened
            ("other", "U", "migration-0012"),
            ("tenant-wide", "A", "migration-0012"), ("tenant-wide", "B", "migration-0012"),
            ("tenant-wide", "C", "migration-0012"),
        ]
    with eng.begin() as c:
        _migrate(c, "0011", down=True)
    with eng.begin() as c:
        assert grants(c) == [("explicit", "A", "office")]                        # only our rows removed
    with eng.begin() as c:
        _migrate(c, "head")                                                       # and up again, idempotent
        assert len(grants(c)) == 7
    eng.dispose()
