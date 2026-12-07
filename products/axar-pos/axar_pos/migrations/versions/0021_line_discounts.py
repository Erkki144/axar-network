"""line discounts with a reason ("allahindlus") and the POS limit for them

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-07

Owner 07.12: a table bill line can get a percentage discount with a reason; above
the POS limit a different manager approves it. The sale line keeps the discount
(pct, reason, cents) so receipts, refunds and R2 can prove gross = unit × qty − discount.
Additive columns; existing sale lines have discount_cents 0.
"""

import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("order_lines", sa.Column("discount_pct", sa.Integer(), nullable=True))
    op.add_column("order_lines", sa.Column("discount_reason", sa.String(20), nullable=True))
    op.add_column("order_lines", sa.Column("discount_text", sa.String(140), nullable=True))
    op.add_column("order_lines", sa.Column("discount_by", sa.String(64), nullable=True))
    op.add_column("order_lines", sa.Column("discount_approved_by", sa.String(64), nullable=True))
    op.add_column("sale_lines", sa.Column("discount_pct", sa.Integer(), nullable=True))
    op.add_column("sale_lines", sa.Column("discount_reason", sa.String(20), nullable=True))
    op.add_column("sale_lines", sa.Column("discount_cents", sa.BigInteger(), nullable=False, server_default="0"))
    op.add_column("pos_settings", sa.Column("discount_free_pct", sa.Integer(), nullable=False, server_default="10"))


def downgrade() -> None:
    op.drop_column("pos_settings", "discount_free_pct")
    for c in ("discount_cents", "discount_reason", "discount_pct"):
        op.drop_column("sale_lines", c)
    for c in ("discount_approved_by", "discount_by", "discount_text", "discount_reason", "discount_pct"):
        op.drop_column("order_lines", c)
