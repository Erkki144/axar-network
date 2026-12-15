"""products.stock_since: when a menu offer started to consume stock (button audit G8, 15.12)

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-15

An offer can now be linked to a ready stock item from the office at any time. The R9 check
compares each sale with the offer's CURRENT stock setting, so a sale made before the link,
together with a recipe dish, looked like a partly consumed sale. The time is kept from now on;
NULL (existing rows) means "unknown" and is checked exactly as before.
"""

import sqlalchemy as sa
from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("products", sa.Column("stock_since", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("products", "stock_since")
