"""price_variances: late invoice difference that could not be traced (owner gate 18.12)

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-18

A matched invoice used to split its price difference into "still on hand in the receiving
warehouse" and "everything else = COGS". Goods moved to another warehouse or into a semi-finished
product were therefore booked as cost of goods sold although nothing was sold (PRIME 18.12:
10 -> 20 EUR, 13 EUR stock + 7 EUR COGS, no sale). The difference now follows the goods; the part
that cannot be followed with certainty is stored here as an open variance, never as COGS.

late_cost_shares (#198, PRIME 19.12): the COGS part of that difference per sale line, so a refund that
puts the goods back into stock later brings their share of the difference back with them.
"""

import sqlalchemy as sa
from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "price_variances",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("document_id", sa.String(36), sa.ForeignKey("supplier_documents.id"), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("item_id", sa.Integer(), sa.ForeignKey("items.id"), nullable=False),
        sa.Column("at_item_id", sa.Integer(), sa.ForeignKey("items.id"), nullable=False),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouses.id"), nullable=False),
        sa.Column("amount_cents", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.String(32), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "document_id", "seq", name="uq_price_variance_seq"),
    )
    op.create_index("ix_price_variances_tenant_id", "price_variances", ["tenant_id"])
    op.create_index("ix_price_variances_document_id", "price_variances", ["document_id"])
    op.create_table(
        "late_cost_shares",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("document_id", sa.String(36), sa.ForeignKey("supplier_documents.id"), nullable=False),
        sa.Column("refund_id", sa.String(36), nullable=False, server_default=""),
        sa.Column("sale_id", sa.String(36), nullable=False),
        sa.Column("sale_ref_line", sa.Integer(), nullable=False),
        sa.Column("item_id", sa.Integer(), sa.ForeignKey("items.id"), nullable=False),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouses.id"), nullable=False),
        sa.Column("qty_micro", sa.BigInteger(), nullable=False),
        sa.Column("others_micro", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("amount_cents", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "document_id", "refund_id", "sale_id", "sale_ref_line",
                            name="uq_late_cost_share"),
    )
    op.create_index("ix_late_cost_shares_tenant_id", "late_cost_shares", ["tenant_id"])
    op.create_index("ix_late_cost_shares_document_id", "late_cost_shares", ["document_id"])
    op.create_index("ix_late_cost_shares_sale_id", "late_cost_shares", ["sale_id"])
    if op.get_bind().dialect.name == "postgresql":
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        for table in ("price_variances", "late_cost_shares"):
            op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({policy}) WITH CHECK ({policy})")
            op.execute(f"""DO $$ BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
                  GRANT SELECT, INSERT ON {table} TO axar_app;
                  GRANT USAGE, SELECT ON SEQUENCE {table}_id_seq TO axar_app;
                END IF;
              END $$""")


def downgrade() -> None:
    op.drop_index("ix_late_cost_shares_sale_id", table_name="late_cost_shares")
    op.drop_index("ix_late_cost_shares_document_id", table_name="late_cost_shares")
    op.drop_index("ix_late_cost_shares_tenant_id", table_name="late_cost_shares")
    op.drop_table("late_cost_shares")
    op.drop_index("ix_price_variances_document_id", table_name="price_variances")
    op.drop_index("ix_price_variances_tenant_id", table_name="price_variances")
    op.drop_table("price_variances")
