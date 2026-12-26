"""Optional explicit source publication for an outlet draft; no inferred backfill."""
import sqlalchemy as sa
from alembic import op

revision = "0060"
down_revision = "0059"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("menu_drafts", sa.Column("source_publication_id", sa.Integer(), nullable=True))
    op.create_foreign_key("fk_menu_draft_source_publication", "menu_drafts", "menu_publications",
                          ["source_publication_id"], ["id"])


def downgrade():
    op.drop_constraint("fk_menu_draft_source_publication", "menu_drafts", type_="foreignkey")
    op.drop_column("menu_drafts", "source_publication_id")
