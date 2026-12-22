"""stocktake_write_off: stock write-off and stocktake (inventuur) (#60 S1 / gap G1)

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-18

Stock could only leave the warehouse by sale, production, transfer or supplier return:
spoiled, broken or eaten goods and the difference found by counting had no document.

- ``stock_write_offs``: one write-off document (reason, note, value); its lines are the
  ``write_off`` stock movements. (tenant, Idempotency-Key) is unique, so a retry books once.
- ``stock_counts`` + ``stock_count_lines``: a count of one warehouse at a moment ``as_of``;
  draft -> posted | cancelled. Posting books ``count_gain`` / ``count_loss`` movements and
  keeps the book quantity, the adjustment and its value per line.
"""

import sqlalchemy as sa
from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "stock_write_offs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouses.id"), nullable=False),
        sa.Column("reason", sa.String(16), nullable=False),
        sa.Column("note", sa.String(300), nullable=True),
        sa.Column("value_cents", sa.BigInteger(), nullable=False),
        sa.Column("idempotency_key", sa.String(64), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_write_off_idempotency"),
    )
    op.create_index("ix_stock_write_offs_tenant_id", "stock_write_offs", ["tenant_id"])
    op.create_table(
        "stock_counts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouses.id"), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("note", sa.String(300), nullable=True),
        sa.Column("gain_cents", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("loss_cents", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("posted_by", sa.String(64), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_stock_counts_tenant_id", "stock_counts", ["tenant_id"])
    op.create_index("ix_stock_counts_warehouse_status", "stock_counts", ["tenant_id", "warehouse_id", "status"])
    op.create_table(
        "stock_count_lines",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("count_id", sa.String(36), sa.ForeignKey("stock_counts.id"), nullable=False),
        sa.Column("item_id", sa.Integer(), sa.ForeignKey("items.id"), nullable=False),
        sa.Column("counted_qty_micro", sa.BigInteger(), nullable=True),
        sa.Column("confirm_zero", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("book_qty_micro", sa.BigInteger(), nullable=True),
        sa.Column("adjustment_qty_micro", sa.BigInteger(), nullable=True),
        sa.Column("adjustment_value_cents", sa.BigInteger(), nullable=True),
        sa.UniqueConstraint("count_id", "item_id", name="uq_stock_count_line"),
    )
    op.create_index("ix_stock_count_lines_tenant_id", "stock_count_lines", ["tenant_id"])
    op.create_index("ix_stock_count_lines_count_id", "stock_count_lines", ["count_id"])
    if op.get_bind().dialect.name == "postgresql":
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        for table in ("stock_write_offs", "stock_counts", "stock_count_lines"):
            op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT ON stock_write_offs TO axar_app;
              GRANT SELECT, INSERT, UPDATE ON stock_counts TO axar_app;
              GRANT SELECT, INSERT, UPDATE ON stock_count_lines TO axar_app;
              GRANT USAGE, SELECT ON SEQUENCE stock_count_lines_id_seq TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    op.drop_index("ix_stock_count_lines_count_id", table_name="stock_count_lines")
    op.drop_index("ix_stock_count_lines_tenant_id", table_name="stock_count_lines")
    op.drop_table("stock_count_lines")
    op.drop_index("ix_stock_counts_warehouse_status", table_name="stock_counts")
    op.drop_index("ix_stock_counts_tenant_id", table_name="stock_counts")
    op.drop_table("stock_counts")
    op.drop_index("ix_stock_write_offs_tenant_id", table_name="stock_write_offs")
    op.drop_table("stock_write_offs")
