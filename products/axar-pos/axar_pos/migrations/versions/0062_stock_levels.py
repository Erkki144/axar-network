"""stock_levels: when goods are ordered and up to how much, per warehouse (roadmap 3.6)

Additive. No row, or an empty minimum = nobody asked to be told. Nothing is ordered or booked by it.
0053, 0054 and 0056-0061 are held by open drafts: whichever merges later moves its down_revision.
A cleared minimum is an UPDATE to NULL, so the app gets no DELETE.
"""

import sqlalchemy as sa
from alembic import op

revision = "0062"
down_revision = "0055"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "stock_levels",
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("item_id", sa.Integer(), sa.ForeignKey("items.id"), primary_key=True, autoincrement=False),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouses.id"), primary_key=True, autoincrement=False),
        sa.Column("min_qty_micro", sa.BigInteger(), nullable=True),
        sa.Column("target_qty_micro", sa.BigInteger(), nullable=True),
        sa.Column("changed_by", sa.String(64), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("min_qty_micro IS NULL OR min_qty_micro > 0", name="ck_stock_level_min_positive"),
        sa.CheckConstraint("target_qty_micro IS NULL OR (min_qty_micro IS NOT NULL AND target_qty_micro >= min_qty_micro)",
                           name="ck_stock_level_target"),
    )
    op.create_index("ix_stock_levels_tenant_id", "stock_levels", ["tenant_id"])
    if op.get_bind().dialect.name == "postgresql":
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute("ALTER TABLE stock_levels ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON stock_levels USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT ON stock_levels TO axar_app;
              GRANT UPDATE (min_qty_micro, target_qty_micro, changed_by, changed_at) ON stock_levels TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    op.drop_index("ix_stock_levels_tenant_id", table_name="stock_levels")
    op.drop_table("stock_levels")
