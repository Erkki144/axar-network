"""late_cost_shares.part: one invoice may reach the same sale line more than once (F146)

Two ingredients of one soup change their price on the same invoice: both differences follow the soup to the
sale line it was sold on. Each posting of the invoice keeps its own share there. Rows written before are part 0.

Downgrade refuses (the old rule cannot be created) while an invoice holds two shares of one sale line.
"""

import sqlalchemy as sa
from alembic import op

revision = "0076"
down_revision = "0075"
branch_labels = None
depends_on = None

NAME, KEY = "uq_late_cost_share", ["tenant_id", "document_id", "refund_id", "sale_id", "sale_ref_line"]


def upgrade() -> None:
    op.add_column("late_cost_shares", sa.Column("part", sa.Integer(), nullable=False, server_default="0"))
    op.drop_constraint(NAME, "late_cost_shares", type_="unique")
    op.create_unique_constraint(NAME, "late_cost_shares", [*KEY, "part"])


def downgrade() -> None:
    op.drop_constraint(NAME, "late_cost_shares", type_="unique")
    op.create_unique_constraint(NAME, "late_cost_shares", KEY)
    op.drop_column("late_cost_shares", "part")
