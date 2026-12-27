"""revoke_unused_delete: the app role loses DELETE where the app never deletes (A1, #60 night 18.12)

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-18

Measured, not assumed: ``information_schema.table_privileges`` showed DELETE for the app role on
18 tables; the app deletes rows in only 5 of them (kitchen_routes, order_lines,
product_availability, product_barcodes, staff_register_grants — found by reading every ``delete(`` /
``s.delete(`` / delete-orphan in the code; the per-statement test recorder saw 4 of them, and
product_barcodes is pinned by its own test here). ``staff_roles`` has a delete-orphan relationship,
but roles are only ever assigned to NEW staff (create_staff, bootstrap), never replaced or removed,
so its DELETE is unused too. On the 13 below a DELETE could only come from a bug or an attacker with the app's
credentials, and several of them carry money or numbering state (drawer sessions, refund
allocations, sale refund state, counters). Rows there are closed or deactivated, never removed.
The owner role keeps full rights (migrations, backup restore). PostgreSQL only.
"""

from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None

TABLES = ("approvals", "dining_tables", "drawer_sessions", "kitchen_tickets", "locations", "orders", "products",
          "refund_allocations", "sale_refund_state", "staff", "staff_roles", "tenant_counters", "registers")


def _each(verb: str) -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    stmts = " ".join(f"{verb} DELETE ON {t} {'FROM' if verb == 'REVOKE' else 'TO'} axar_app;" for t in TABLES)
    op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN {stmts} END IF; END $$")


def upgrade() -> None:
    _each("REVOKE")


def downgrade() -> None:
    _each("GRANT")
