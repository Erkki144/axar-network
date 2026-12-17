"""products.stock_since: when a menu offer started to consume stock (button audit G8, 15.12)

Revision ID: 0032
Revises: 0030
Create Date: 2026-12-15

0031 is used by two other open pull requests (#179, #183); whichever of the three merges later
points its down_revision at the one before it.

An offer can now be linked to a ready stock item from the office at any time. The R9 check
compares each sale with the offer's CURRENT stock setting, so a sale made before the link,
together with a recipe dish, looked like a partly consumed sale. The time is kept from now on;
NULL (existing rows) means "unknown" and is checked exactly as before.
"""

import sqlalchemy as sa
from alembic import op

revision = "0032"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("products", sa.Column("stock_since", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("products", "stock_since")
