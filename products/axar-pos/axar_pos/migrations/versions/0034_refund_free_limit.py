"""refund_free_limit: a cashier refunds alone up to a set amount per sale (#48)

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-18

Owner rule (#48): cashiers request refunds, a manager approves above a configurable
limit. ``pos_settings.refund_free_cents`` is that limit, cumulative per original sale;
``refund_free_staff_cents_24h`` caps what one staff member refunds without a manager
in any rolling 24 h (across sales, tills and shifts: a new shift does not reset it).
Manager-less refunds need BOTH limits above 0; 0 (the default) keeps the earlier
behaviour: every refund needs a manager.
"""

import sqlalchemy as sa
from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("pos_settings",
                  sa.Column("refund_free_cents", sa.BigInteger(), nullable=False, server_default="0"))
    op.add_column("pos_settings",
                  sa.Column("refund_free_staff_cents_24h", sa.BigInteger(), nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("pos_settings") as b:
        b.drop_column("refund_free_staff_cents_24h")
        b.drop_column("refund_free_cents")
