"""late_cost_shares.credit_id, price_variances.credit_id: which later discount a difference comes from

Additive: 0 = the invoice itself, so every row that stands keeps its meaning. A discount is a line of a
supplier's credit note (0078) and is spread like the difference of a late invoice (ADR-0011).

Downgrade refuses while a discount stands. Whichever draft merges later moves its down_revision.
"""

import sqlalchemy as sa
from alembic import op

revision = "0081"
down_revision = "0078"
branch_labels = None
depends_on = None

RULES = {"late_cost_shares": ("uq_late_cost_share", ["tenant_id", "document_id", "refund_id", "sale_id", "sale_ref_line", "part"]),
         "price_variances": ("uq_price_variance_seq", ["tenant_id", "document_id", "seq"])}


def upgrade() -> None:
    for table, (name, key) in RULES.items():
        op.add_column(table, sa.Column("credit_id", sa.Integer(), nullable=False, server_default="0"))
        op.drop_constraint(name, table, type_="unique")
        op.create_unique_constraint(name, table, [*key, "credit_id"])


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM supplier_credit_lines WHERE source LIKE 'discount:%'")):
        raise RuntimeError("a supplier's discount exists; downgrading would forget where its cost went")
    for table, (name, key) in RULES.items():
        op.drop_constraint(name, table, type_="unique")
        op.create_unique_constraint(name, table, key)
        op.drop_column(table, "credit_id")
