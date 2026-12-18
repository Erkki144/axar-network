"""sale_stock_source: the sales warehouse is fixed on the sale (#69 part 1)

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-17

Stock is consumed by the outbox worker after the sale commits. Until now the
worker looked up the place's CURRENT default warehouse („Müük võtab siit“), so
a change between the sale and the worker run (a backlog, a blocked consumer,
a retry) took the sale's stock from the new warehouse. ``sales.stock_warehouse_id``
records the warehouse that was the sales warehouse when the sale was made.
Existing sales stay NULL and keep the old behaviour; no row is rewritten.

NOTE: open drafts #179/#183 add 0031 and #156 adds 0032, all on 0030. Whichever
merges later re-points ``down_revision`` to the then-current head.
"""

import sqlalchemy as sa
from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sales", sa.Column("stock_warehouse_id", sa.Integer(), sa.ForeignKey("warehouses.id"),
                                     nullable=True))


def downgrade() -> None:
    op.drop_column("sales", "stock_warehouse_id")
