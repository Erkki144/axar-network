"""Freeze reporting classification on new sale lines; old lines remain unknown."""
import sqlalchemy as sa
from alembic import op

revision = "0058"
down_revision = "0057"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sale_lines", sa.Column("reporting_group_path", sa.Text(), nullable=True))
    op.add_column("sale_lines", sa.Column("reporting_group_source", sa.String(8), nullable=True))


def downgrade():
    op.drop_column("sale_lines", "reporting_group_source")
    op.drop_column("sale_lines", "reporting_group_path")
