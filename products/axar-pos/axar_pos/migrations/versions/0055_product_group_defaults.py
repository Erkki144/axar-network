"""product_groups.default_tax / default_station: what a new product takes from its group (owner 25.12)

Additive. NULL = the group says nothing itself; the nearest group above it that does is asked.
Existing products are not touched, now or when a group changes.
0053 is held by #294 and 0054 by #315: whichever merges later moves its down_revision.
"""

import sqlalchemy as sa
from alembic import op

revision = "0055"
down_revision = "0052"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("product_groups", sa.Column("default_tax", sa.String(32), nullable=True))
    op.add_column("product_groups", sa.Column("default_station", sa.String(16), nullable=True))


def downgrade() -> None:
    op.drop_column("product_groups", "default_station")
    op.drop_column("product_groups", "default_tax")
