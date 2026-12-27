"""recipe_lines.loss_bp: what share of the ingredient is lost before it is used (peel, bones, trimmings)

Additive. qty_micro stays what is taken from stock, so consumption and costs do not change.
NULL = no loss was given. Whichever draft merges later moves its down_revision.
"""

import sqlalchemy as sa
from alembic import op

revision = "0075"
down_revision = "0074"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("recipe_lines", sa.Column("loss_bp", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("recipe_lines", "loss_bp")
