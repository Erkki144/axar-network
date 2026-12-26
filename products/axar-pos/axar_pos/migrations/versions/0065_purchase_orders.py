"""purchase_orders: what was ordered from a supplier and is on its way (roadmap 3.6)

Additive. What arrived is never written here: it is counted from the posted papers that name the order
(supplier_documents.order_id). 0053, 0054, 0056-0061 and 0063 are held by open drafts: whichever merges later
moves its down_revision.
"""

import sqlalchemy as sa
from alembic import op

revision = "0065"
down_revision = "0064"
branch_labels = None
depends_on = None

TABLES = ("purchase_orders", "purchase_order_lines")


def upgrade() -> None:
    op.create_table(
        "purchase_orders",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("supplier_id", sa.Integer(), sa.ForeignKey("suppliers.id"), nullable=False),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouses.id"), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_by", sa.String(64), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_purchase_orders_tenant_id", "purchase_orders", ["tenant_id"])
    op.create_table(
        "purchase_order_lines",
        sa.Column("order_id", sa.String(36), sa.ForeignKey("purchase_orders.id"), primary_key=True),
        sa.Column("item_id", sa.Integer(), sa.ForeignKey("items.id"), primary_key=True, autoincrement=False),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("qty_micro", sa.BigInteger(), nullable=False),
        sa.Column("pack_id", sa.Integer(), sa.ForeignKey("item_packs.id"), nullable=True),
        sa.Column("pack_count", sa.Integer(), nullable=True),
        sa.CheckConstraint("qty_micro > 0", name="ck_purchase_order_qty_positive"),
        sa.CheckConstraint("(pack_id IS NULL) = (pack_count IS NULL)", name="ck_purchase_order_pack_pair"),
    )
    op.create_index("ix_purchase_order_lines_tenant_id", "purchase_order_lines", ["tenant_id"])
    op.add_column("supplier_documents", sa.Column("order_id", sa.String(36), nullable=True))
    op.create_index("ix_supplier_documents_order_id", "supplier_documents", ["order_id"])
    if op.get_bind().dialect.name == "postgresql":
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        for t in TABLES:
            op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
            op.execute(f"CREATE POLICY tenant_isolation ON {t} USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT ON purchase_orders, purchase_order_lines TO axar_app;
              GRANT UPDATE (closed_by, closed_at) ON purchase_orders TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    op.drop_index("ix_supplier_documents_order_id", table_name="supplier_documents")
    op.drop_column("supplier_documents", "order_id")
    op.drop_table("purchase_order_lines")
    op.drop_table("purchase_orders")
