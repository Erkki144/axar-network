"""The table or stand number of a sale ("Laud / tunnus"), typed at the till or taken from the bill's table.

Old sales and orders stay without one. 0066-0070 are left for the PEOPLE work; whichever merges later re-points its
down_revision (docs/MIGRATIONS.md)."""
import sqlalchemy as sa
from alembic import op

revision = "0071"
down_revision = "0060"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sales", sa.Column("marker", sa.String(100), nullable=True))
    op.add_column("orders", sa.Column("marker", sa.String(100), nullable=True))


def downgrade():
    op.drop_column("orders", "marker")
    op.drop_column("sales", "marker")
