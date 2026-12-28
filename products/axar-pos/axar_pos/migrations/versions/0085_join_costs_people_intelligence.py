"""Join independent cost and people/intelligence migration lineages.

No data is modified by this merge revision. Existing upgrade histories
remain valid; both branches must be applied before this revision.
"""
revision = "0085"
down_revision = ("0082", "0084")
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass
