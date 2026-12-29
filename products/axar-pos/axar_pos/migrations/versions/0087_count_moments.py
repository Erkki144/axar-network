"""stock_count_lines.counted_at, stock_counts.as_you_go: when each shelf was counted

A count takes an hour while the tills sell. The book quantity of an item is taken when that item was counted, not when
the count was started: goods sold in between are not missing. Counts made before (as_you_go = false) keep their one
moment ``as_of``. Additive; the downgrade drops both columns, posted lines keep their book quantity and difference.
"""

import sqlalchemy as sa
from alembic import op

revision = "0087"
down_revision = "0082"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("stock_counts", sa.Column("as_you_go", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("stock_count_lines", sa.Column("counted_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("stock_count_lines", "counted_at")
    op.drop_column("stock_counts", "as_you_go")
