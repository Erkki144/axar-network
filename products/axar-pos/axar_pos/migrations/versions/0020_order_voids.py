"""voids of items the kitchen already has ("tühistus")

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-07

Owner 07.12: a sent item can be taken off an open bill only as a void, with a reason
and a manager's approval; the kitchen gets a void ticket (kitchen_tickets.kind = 'void').

* order_voids: append-only record (who, why, who approved, which void ticket).
  The app role may INSERT and SELECT, never UPDATE or DELETE.
"""

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "order_voids",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("order_id", sa.String(36), sa.ForeignKey("orders.id"), nullable=False),
        sa.Column("ticket_id", sa.String(36), sa.ForeignKey("kitchen_tickets.id"), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("reason_code", sa.String(20), nullable=False),
        sa.Column("reason_text", sa.String(300), nullable=True),
        sa.Column("voided_by", sa.String(64), nullable=False),
        sa.Column("approved_by", sa.String(64), nullable=True),
        sa.Column("approval_id", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("ticket_id"),
    )
    op.create_index("ix_order_voids_tenant_id", "order_voids", ["tenant_id"])
    op.create_index("ix_order_voids_order_id", "order_voids", ["order_id"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE order_voids ENABLE ROW LEVEL SECURITY")
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute(f"CREATE POLICY tenant_isolation ON order_voids USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT ON order_voids TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    op.drop_index("ix_order_voids_order_id", table_name="order_voids")
    op.drop_index("ix_order_voids_tenant_id", table_name="order_voids")
    op.drop_table("order_voids")
    op.execute("DELETE FROM kitchen_ticket_lines WHERE ticket_id IN (SELECT id FROM kitchen_tickets WHERE kind = 'void')")
    op.execute("DELETE FROM kitchen_tickets WHERE kind = 'void'")
