"""refund line disposition (#48 slice 1)

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-06

What happens to returned goods, per refund line: restock (sealed resale goods
back into stock at the cost they left with) | waste (written off, reason
required) | none (no physical movement). Existing refunds become "none",
which is exactly what they did (no refund ever restocked before this).
Additive; refund_lines stays append-only for the app role.
"""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("refund_lines", sa.Column("disposition", sa.String(length=8), nullable=False,
                                            server_default="none"))
    op.add_column("refund_lines", sa.Column("waste_reason", sa.String(length=200), nullable=True))


def downgrade() -> None:
    op.drop_column("refund_lines", "waste_reason")
    op.drop_column("refund_lines", "disposition")
