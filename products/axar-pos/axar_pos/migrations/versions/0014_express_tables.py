"""express tables: card payment in the express sale (day simulation S1)

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-07

The express sale could only take cash: card payments are asynchronous and
their state lives on an order, and an express sale has none. Each register
gets ONE hidden table (kind = 'express', register_id set) created on first
use; the express card / split payment then runs through the same bill and
terminal flow as a table bill (lost answers, declines, recovery). Real
tables are kind = 'table' (every existing row). Additive.
"""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("dining_tables", sa.Column("kind", sa.String(length=16), nullable=False, server_default="table"))
    op.add_column("dining_tables", sa.Column("register_id", sa.Integer(), sa.ForeignKey("registers.id"),
                                             nullable=True))


def downgrade() -> None:
    op.drop_column("dining_tables", "register_id")
    op.drop_column("dining_tables", "kind")
