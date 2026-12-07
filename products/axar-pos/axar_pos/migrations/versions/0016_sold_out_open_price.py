"""sold out marks and open-price ("vaba summa") lines

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-07

* product_availability: one row while a product is sold out at a place
  (the till marks it; deleting the row makes it available again). No money.
* order_lines.unit_price_cents: the amount typed for an open-price product.
* pos_settings.open_price_max_cents: the highest amount a cashier may type
  (owner decision: limits are set in the POS settings). Additive.
"""

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "product_availability",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("locations.id"), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False),
        sa.Column("sold_out_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sold_out_by", sa.String(64), nullable=False),
        sa.UniqueConstraint("tenant_id", "location_id", "product_id", name="uq_product_sold_out"),
    )
    op.create_index("ix_product_availability_tenant_id", "product_availability", ["tenant_id"])
    op.add_column("order_lines", sa.Column("unit_price_cents", sa.BigInteger(), nullable=True))
    op.add_column("pos_settings", sa.Column("open_price_max_cents", sa.BigInteger(), nullable=False,
                                            server_default="20000"))
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE product_availability ENABLE ROW LEVEL SECURITY")
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute(f"CREATE POLICY tenant_isolation ON product_availability USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT, DELETE ON product_availability TO axar_app;
              GRANT USAGE, SELECT ON SEQUENCE product_availability_id_seq TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    op.drop_column("pos_settings", "open_price_max_cents")
    op.drop_column("order_lines", "unit_price_cents")
    op.drop_index("ix_product_availability_tenant_id", table_name="product_availability")
    op.drop_table("product_availability")
