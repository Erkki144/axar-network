"""An open bill keeps the price its goods were put on it at (F61, 24.12).

Additive: lines of bills open during the upgrade keep NULL and are priced as before.
"""

import sqlalchemy as sa
from alembic import op

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("order_lines", sa.Column("held_price_cents", sa.BigInteger(), nullable=True))
    op.add_column("order_lines", sa.Column("priced_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("order_lines", "priced_at")
    op.drop_column("order_lines", "held_price_cents")
