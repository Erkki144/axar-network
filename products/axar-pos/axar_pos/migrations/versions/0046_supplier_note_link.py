"""One matched supplier invoice per delivery note. Do not repair history by guessing."""

from alembic import op
from sqlalchemy import text

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None

NAME = "uq_supplier_document_note_link"


def upgrade() -> None:
    conn = op.get_bind()
    if conn.dialect.name == "postgresql":
        # Prevent a new claim between preflight and index creation.
        # This is an ordinary transactional index build: readers still work.
        op.execute("LOCK TABLE supplier_documents IN SHARE MODE")
    duplicates = conn.scalar(text("""SELECT count(*) FROM (
        SELECT tenant_id, matches_document_id FROM supplier_documents
        WHERE matches_document_id IS NOT NULL
        GROUP BY tenant_id, matches_document_id HAVING count(*) > 1
    ) AS duplicate_links"""))
    if duplicates:
        # Deliberately do not leak document IDs, select a winner, or update any row.
        raise RuntimeError("conflicting supplier invoice links; reconcile the historical documents before upgrading")
    op.create_index(NAME, "supplier_documents", ["tenant_id", "matches_document_id"], unique=True)


def downgrade() -> None:
    # Only the constraint is removed. No document, accounting or stock history is changed.
    op.drop_index(NAME, "supplier_documents")
