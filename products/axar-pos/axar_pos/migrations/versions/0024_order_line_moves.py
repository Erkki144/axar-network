"""order_line_moves: items moved between open bills (owner 08.12)

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-08

"Jaga arve toodete järgi": the waiter moves some items of an open bill to another
table. Append-only record of what moved and how much of it the kitchen already had,
so reconciliation (R11) and voids follow the units. No money moves.
"""

import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "order_line_moves",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("from_order_id", sa.String(36), sa.ForeignKey("orders.id"), nullable=False),
        sa.Column("to_order_id", sa.String(36), sa.ForeignKey("orders.id"), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("sent_quantity", sa.Integer(), nullable=False),
        sa.Column("moved_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_order_line_moves_tenant_id", "order_line_moves", ["tenant_id"])
    op.create_index("ix_order_line_moves_from_order_id", "order_line_moves", ["from_order_id"])
    op.create_index("ix_order_line_moves_to_order_id", "order_line_moves", ["to_order_id"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE order_line_moves ENABLE ROW LEVEL SECURITY")
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute(f"CREATE POLICY tenant_isolation ON order_line_moves USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT ON order_line_moves TO axar_app;
              GRANT USAGE, SELECT ON SEQUENCE order_line_moves_id_seq TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    op.drop_index("ix_order_line_moves_to_order_id", table_name="order_line_moves")
    op.drop_index("ix_order_line_moves_from_order_id", table_name="order_line_moves")
    op.drop_index("ix_order_line_moves_tenant_id", table_name="order_line_moves")
    op.drop_table("order_line_moves")
