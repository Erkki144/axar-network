"""Eat in or takeaway (owner 29.12): a counter sale says whether the customer takes it along."""
import sqlalchemy as sa
from alembic import op

revision = "0106"
down_revision = "0105"
branch_labels = None
depends_on = None

TABLES = ("orders", "sales", "kitchen_tickets")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("away", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    bind = op.get_bind()
    for table in TABLES:
        if bind.scalar(sa.text(f"SELECT count(*) FROM {table} WHERE away")):
            raise RuntimeError("Takeaway sales exist; retain database and approved backup")
    for table in reversed(TABLES):
        op.drop_column(table, "away")
