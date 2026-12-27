"""late_cost_shares: a late invoice's COGS share per sale line, returned with refunded goods (#198)

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-19

The COGS part of a late invoice difference is stored per sale line, so a refund that puts the goods
back into stock later brings their share of the difference back with them (PRIME 19.12).

Own revision on purpose (PRIME 19.12 05:11): this table was first added inside 0038. A database
already upgraded to 0038 (in #201: 0043) would never get it, because Alembic does not re-run an
applied revision. Applied revisions are never edited; new schema goes into a new revision.
"""

import sqlalchemy as sa
from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None


def upgrade() -> None:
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
        op.execute("ALTER TABLE late_cost_shares ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON late_cost_shares USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT ON late_cost_shares TO axar_app;
              GRANT USAGE, SELECT ON SEQUENCE late_cost_shares_id_seq TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    op.drop_index("ix_late_cost_shares_sale_id", table_name="late_cost_shares")
    op.drop_index("ix_late_cost_shares_document_id", table_name="late_cost_shares")
    op.drop_index("ix_late_cost_shares_tenant_id", table_name="late_cost_shares")
    op.drop_table("late_cost_shares")
