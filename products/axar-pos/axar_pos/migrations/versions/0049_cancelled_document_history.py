"""A cancelled draft keeps its whole number, its delivery note and its corrected version (24.12).

Additive: drafts cancelled before it keep NULL and go on showing their marked number.
"""

import sqlalchemy as sa
from alembic import op

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None

COLUMNS = (("cancelled_doc_no", 64), ("cancelled_matches_id", 36), ("replaced_by_id", 36))


def upgrade() -> None:
    for name, size in COLUMNS:
        op.add_column("supplier_documents", sa.Column(name, sa.String(size), nullable=True))


def downgrade() -> None:
    for name, _size in reversed(COLUMNS):
        op.drop_column("supplier_documents", name)
