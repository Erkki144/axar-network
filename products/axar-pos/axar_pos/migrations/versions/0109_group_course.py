"""The course of a product group (owner 30.12, as Odoo does it): what a table orders waits for its turn by itself."""
import sqlalchemy as sa
from alembic import op

revision = "0109"
down_revision = "0108"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("product_groups", sa.Column("course", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("product_groups", "course")
