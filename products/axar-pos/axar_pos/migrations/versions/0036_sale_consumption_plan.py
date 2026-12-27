"""sale_consumption_plan: what a sale takes from stock is fixed at the sale (#69 part 2, V03)

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-18

The stock consumer runs after the sale commits. Until now it resolved the
product's stock mode, variant stock item and recipe version at CONSUMER time,
so a recipe changed from 250 g to 400 g between the sale and a delayed worker
run took 400 g for a 250 g sale. The sale transaction now writes one append-only
``sale_consumption_plans`` row per future stock movement and sets
``sales.consumption_planned``; the consumer then applies exactly that plan.
Older sales stay ``consumption_planned = false`` and keep the old behaviour.
"""

import sqlalchemy as sa
from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sales", sa.Column("consumption_planned", sa.Boolean(), nullable=False,
                                     server_default=sa.text("false")))
    op.create_table(
        "sale_consumption_plans",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("sale_id", sa.String(36), sa.ForeignKey("sales.id"), nullable=False),
        sa.Column("ref_line", sa.Integer(), nullable=False),
        sa.Column("item_id", sa.Integer(), sa.ForeignKey("items.id"), nullable=False),
        sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouses.id"), nullable=False),
        sa.Column("qty_micro", sa.BigInteger(), nullable=False),
        sa.Column("recipe_id", sa.Integer(), sa.ForeignKey("recipes.id"), nullable=True),
        sa.Column("recipe_version", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "sale_id", "ref_line", "item_id", name="uq_sale_consumption_plan"),
        sa.CheckConstraint("qty_micro > 0", name="ck_sale_consumption_plan_qty"),
    )
    op.create_index("ix_sale_consumption_plans_tenant_id", "sale_consumption_plans", ["tenant_id"])
    op.create_index("ix_sale_consumption_plans_sale_id", "sale_consumption_plans", ["sale_id"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE sale_consumption_plans ENABLE ROW LEVEL SECURITY")
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute(f"CREATE POLICY tenant_isolation ON sale_consumption_plans USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT ON sale_consumption_plans TO axar_app;
              GRANT USAGE, SELECT ON SEQUENCE sale_consumption_plans_id_seq TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    op.drop_index("ix_sale_consumption_plans_sale_id", table_name="sale_consumption_plans")
    op.drop_index("ix_sale_consumption_plans_tenant_id", table_name="sale_consumption_plans")
    op.drop_table("sale_consumption_plans")
    op.drop_column("sales", "consumption_planned")
