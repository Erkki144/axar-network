"""invoice_credit: credit an unpaid (part of a) transfer invoice (#48)

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-17

A sale paid by bank transfer could not be refunded. Its refund is a credit note:
no money moves, the customer owes less. ``customer_invoices.credited_cents`` is
the part of the invoice credited by such refunds; the original ``amount_cents``
is never changed. Open balance = amount − paid − credited.
"""

import sqlalchemy as sa
from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("customer_invoices",
                  sa.Column("credited_cents", sa.BigInteger(), nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("customer_invoices") as b:
        b.drop_column("credited_cents")
