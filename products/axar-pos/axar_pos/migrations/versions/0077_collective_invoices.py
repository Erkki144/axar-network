"""supplier_invoice_notes and supplier_document_lines.note_id: one invoice for several delivery notes

Additive. An invoice of one delivery note stays as it was (matches_document_id, no rows here). An invoice of
several names them all here, each of its lines names the note its goods came with, and matches_document_id holds
the first of them, so everything that asks "is this the invoice of goods already received" goes on working.
A note has at most one live invoice; a cancelled draft frees its notes (active = false) and stays readable.

Downgrade refuses while such an invoice exists: its other notes would be forgotten.
"""

import sqlalchemy as sa
from alembic import op

revision = "0077"
down_revision = "0076"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "supplier_invoice_notes",
        sa.Column("invoice_id", sa.String(36), sa.ForeignKey("supplier_documents.id"), primary_key=True),
        sa.Column("note_id", sa.String(36), sa.ForeignKey("supplier_documents.id"), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.create_index("uq_supplier_invoice_note", "supplier_invoice_notes", ["tenant_id", "note_id"], unique=True,
                    postgresql_where=sa.text("active"), sqlite_where=sa.text("active"))
    op.add_column("supplier_document_lines", sa.Column("note_id", sa.String(36), nullable=True))
    if op.get_bind().dialect.name == "postgresql":
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute("ALTER TABLE supplier_invoice_notes ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON supplier_invoice_notes USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT ON supplier_invoice_notes TO axar_app;
              GRANT UPDATE (active) ON supplier_invoice_notes TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM supplier_invoice_notes")):
        raise RuntimeError("an invoice of several delivery notes exists; downgrading would forget its notes")
    op.drop_column("supplier_document_lines", "note_id")
    op.drop_table("supplier_invoice_notes")
