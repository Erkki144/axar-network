"""bill merge: orders.merged_into ("ühenda arved")

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-07

Owner 07.12: two open bills become one. The source bill keeps its id, kitchen
tickets and voids as history, gets status 'merged' and points to the bill that
now holds its lines. Additive, nullable column.
"""

import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("merged_into", sa.String(36), sa.ForeignKey("orders.id"), nullable=True))


def downgrade() -> None:
    op.drop_column("orders", "merged_into")
