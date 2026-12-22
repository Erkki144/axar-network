"""kitchen notes on order, sale and ticket lines ("ilma sibulata")

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-07

Owner 07.12: a till must pass a short note with an item to the kitchen. Additive,
nullable columns; existing rows have no note.
"""

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

TABLES = ("order_lines", "sale_lines", "kitchen_ticket_lines")


def upgrade() -> None:
    for t in TABLES:
        op.add_column(t, sa.Column("note", sa.String(140), nullable=True))


def downgrade() -> None:
    for t in reversed(TABLES):
        op.drop_column(t, "note")
