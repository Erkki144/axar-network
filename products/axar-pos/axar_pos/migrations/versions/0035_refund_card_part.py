"""refund_card_part: how much of a refund went back to the card (#48 slice 3)

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-16

A mixed (cash + card) sale is refunded card first, the rest in cash. The refund
keeps both parts: ``cash_paid_cents`` (existing) and ``card_refund_cents``.
Existing card refunds sent their whole total to the card.
"""

import sqlalchemy as sa
from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("refunds", sa.Column("card_refund_cents", sa.BigInteger(), nullable=False, server_default="0"))
    op.execute("UPDATE refunds SET card_refund_cents = total_cents WHERE payment_method = 'card'")


def downgrade() -> None:
    with op.batch_alter_table("refunds") as batch:
        batch.drop_column("card_refund_cents")
