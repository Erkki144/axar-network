"""product variants: "Latte · kaerapiim" is a product of its own, linked to "Latte" (owner 08.12)

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-08

A forced choice (milk, size, doneness) is a VARIANT: a normal product with its own SKU,
price (four eyes as always), VAT and kitchen station, linked to the base product. The till
asks which one; the server refuses the base product while it has active variants. Bills,
tickets, receipts and reconciliation stay one line per product.
"""

import sqlalchemy as sa
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("products") as b:
        b.add_column(sa.Column("variant_of_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=True))
        b.add_column(sa.Column("variant_label", sa.String(60), nullable=True))
    op.create_index("ix_products_variant_of_id", "products", ["variant_of_id"])


def downgrade() -> None:
    op.drop_index("ix_products_variant_of_id", table_name="products")
    with op.batch_alter_table("products") as b:
        b.drop_column("variant_label")
        b.drop_column("variant_of_id")
