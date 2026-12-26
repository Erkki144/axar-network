"""product_stock_settings, sales_warehouse_settings: what a sale took from stock, from which warehouse, since when (F107)

Additive and append-only. What stands at the upgrade is written with the moment of the upgrade: how it was
before that is not known and is not claimed.
0053 is held by #294, 0054 by #315/#323, 0056-0060 by the menu chain, 0061 and 0062 by claims of 26.12:
whichever merges later moves its down_revision.
"""

import sqlalchemy as sa
from alembic import op

revision = "0063"
down_revision = "0055"
branch_labels = None
depends_on = None

TABLES = ("product_stock_settings", "sales_warehouse_settings")


def upgrade() -> None:
    op.create_table(
        "product_stock_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False),
        sa.Column("mode", sa.String(8), nullable=False),
        sa.Column("item_id", sa.Integer(), sa.ForeignKey("items.id"), nullable=True),
        sa.Column("since", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_product_stock_settings_product_id", "product_stock_settings", ["product_id"])
    op.create_table(
        "sales_warehouse_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("locations.id"), nullable=False),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouses.id"), nullable=True),
        sa.Column("since", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_sales_warehouse_settings_location_id", "sales_warehouse_settings", ["location_id"])
    for table in TABLES:
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])
    op.execute("INSERT INTO product_stock_settings (tenant_id, product_id, mode, item_id, since) "
               "SELECT tenant_id, id, stock_mode, stock_item_id, CURRENT_TIMESTAMP FROM products ORDER BY id")
    op.execute("INSERT INTO sales_warehouse_settings (tenant_id, location_id, warehouse_id, since) "
               "SELECT tenant_id, location_id, id, CURRENT_TIMESTAMP FROM warehouses WHERE is_default ORDER BY id")
    if op.get_bind().dialect.name == "postgresql":
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        for table in TABLES:
            op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({policy}) WITH CHECK ({policy})")
            op.execute(f"""DO $$ BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
                  GRANT SELECT, INSERT ON {table} TO axar_app;
                  GRANT USAGE, SELECT ON SEQUENCE {table}_id_seq TO axar_app;
                END IF;
              END $$""")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
