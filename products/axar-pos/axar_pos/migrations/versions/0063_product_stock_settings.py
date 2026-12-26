"""product_stock_settings: what a sale of an offer took from stock, and since when (F107)

Additive and append-only. Nothing is filled in for old products: the first change after the upgrade
also writes how the offer was before it.
0053 is held by #294, 0054 by #315/#323, 0056-0060 by the menu chain, 0061 and 0062 by claims of 26.12:
whichever merges later moves its down_revision.
"""

import sqlalchemy as sa
from alembic import op

revision = "0063"
down_revision = "0055"
branch_labels = None
depends_on = None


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
    op.create_index("ix_product_stock_settings_tenant_id", "product_stock_settings", ["tenant_id"])
    op.create_index("ix_product_stock_settings_product_id", "product_stock_settings", ["product_id"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE product_stock_settings ENABLE ROW LEVEL SECURITY")
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute(f"CREATE POLICY tenant_isolation ON product_stock_settings USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT ON product_stock_settings TO axar_app;
              GRANT USAGE, SELECT ON SEQUENCE product_stock_settings_id_seq TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    op.drop_table("product_stock_settings")
