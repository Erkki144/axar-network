"""items.allergens: which of the 14 allergens the goods contain, as a person marked them

Additive. NULL = nobody has checked these goods yet; '' = checked, none of them.
0066-0070 (PEOPLE), 0071-0072 (#366) and 0073 are held by open drafts: whichever merges later moves its down_revision.
"""

import sqlalchemy as sa
from alembic import op

revision = "0074"
down_revision = "0054"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("items", sa.Column("allergens", sa.String(200), nullable=True))


def downgrade() -> None:
    op.drop_column("items", "allergens")
