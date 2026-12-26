"""The refund number printed on the customer's paper (#81).

Additive: existing refunds keep NULL and go on showing refund_no.
"""

import sqlalchemy as sa
from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("refunds", sa.Column("refund_label", sa.String(40), nullable=True))


def downgrade() -> None:
    op.drop_column("refunds", "refund_label")
