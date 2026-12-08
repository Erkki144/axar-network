"""kitchens, kitchen routes and per-line kitchen on tickets (owner 08.12)

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-08

Owner 08.12: the office decides from which till which kitchen (and its printer) gets
the items. A ticket stays one order number for the customer; each LINE carries the
kitchen that makes it and when that kitchen finished it.

* kitchens: name + printer per location.
* kitchen_routes: (location, register or NULL = location default, station) -> kitchen.
  One route per key; NULL register is the default (unique via a partial index on PG,
  checked in code on SQLite).
* kitchen_ticket_lines.kitchen_id / ready_at: nullable; old lines stay unrouted.
"""

import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def _rls(table: str, grants: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    policy = "tenant_id = current_setting('app.tenant_id', true)"
    op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({policy}) WITH CHECK ({policy})")
    op.execute(f"""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
          GRANT {grants} ON {table} TO axar_app;
          GRANT USAGE, SELECT ON SEQUENCE {table}_id_seq TO axar_app;
        END IF;
      END $$""")


def upgrade() -> None:
    op.create_table(
        "kitchens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("locations.id"), nullable=False),
        sa.Column("name", sa.String(60), nullable=False),
        sa.Column("printer_name", sa.String(60), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "location_id", "name", name="uq_kitchen_name"),
    )
    op.create_index("ix_kitchens_tenant_id", "kitchens", ["tenant_id"])
    op.create_table(
        "kitchen_routes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("locations.id"), nullable=False),
        sa.Column("register_id", sa.Integer(), sa.ForeignKey("registers.id"), nullable=True),
        sa.Column("station", sa.String(16), nullable=False),
        sa.Column("kitchen_id", sa.Integer(), sa.ForeignKey("kitchens.id"), nullable=False),
    )
    op.create_index("ix_kitchen_routes_tenant_id", "kitchen_routes", ["tenant_id"])
    # One route per till and station, and one place default per station (partial unique indexes,
    # declared on the model as well so the schema has no drift).
    op.create_index("uq_kitchen_route_register", "kitchen_routes", ["tenant_id", "register_id", "station"],
                    unique=True, postgresql_where=sa.text("register_id IS NOT NULL"),
                    sqlite_where=sa.text("register_id IS NOT NULL"))
    op.create_index("uq_kitchen_route_default", "kitchen_routes", ["tenant_id", "location_id", "station"],
                    unique=True, postgresql_where=sa.text("register_id IS NULL"),
                    sqlite_where=sa.text("register_id IS NULL"))
    with op.batch_alter_table("kitchen_ticket_lines") as b:
        b.add_column(sa.Column("kitchen_id", sa.Integer(), sa.ForeignKey("kitchens.id"), nullable=True))
        b.add_column(sa.Column("ready_at", sa.DateTime(timezone=True), nullable=True))
    if op.get_bind().dialect.name == "postgresql":
        _rls("kitchens", "SELECT, INSERT, UPDATE")
        _rls("kitchen_routes", "SELECT, INSERT, UPDATE, DELETE")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT UPDATE (ready_at) ON kitchen_ticket_lines TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    with op.batch_alter_table("kitchen_ticket_lines") as b:
        b.drop_column("ready_at")
        b.drop_column("kitchen_id")
    op.drop_table("kitchen_routes")
    op.drop_table("kitchens")
