"""price_variances: late invoice difference that could not be traced (owner gate 18.12)

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-18

A matched invoice used to split its price difference into "still on hand in the receiving
warehouse" and "everything else = COGS". Goods moved to another warehouse or into a semi-finished
product were therefore booked as cost of goods sold although nothing was sold (PRIME 18.12:
10 -> 20 EUR, 13 EUR stock + 7 EUR COGS, no sale). The difference now follows the goods; the part
that cannot be followed with certainty is stored here as an open variance, never as COGS.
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
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE price_variances ENABLE ROW LEVEL SECURITY")
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute(f"CREATE POLICY tenant_isolation ON price_variances USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT ON price_variances TO axar_app;
              GRANT USAGE, SELECT ON SEQUENCE price_variances_id_seq TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    op.drop_index("ix_price_variances_document_id", table_name="price_variances")
    op.drop_index("ix_price_variances_tenant_id", table_name="price_variances")
    op.drop_table("price_variances")
