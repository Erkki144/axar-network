"""orders.guests: how many sit at the table (owner 30.12). NULL = nobody counted; no sum depends on it."""
import sqlalchemy as sa
from alembic import op

revision = "0112"
down_revision = "0111"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("guests", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("orders", "guests")
