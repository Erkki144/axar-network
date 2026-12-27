"""receiving_checks: line-by-line receiving check of a supplier document (PRODUCT CORE S2)

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-18

A delivery is checked line by line against the paper: OK, short, damaged or extra. Until now the
receiver had to retype the line and the paper figures were lost.

- ``supplier_documents.review``: this document is received line by line; it can be posted only
  when every line has a check. Old and ordinary documents keep ``false`` and behave as before.
- ``receiving_checks``: append-only. One row per check; a changed mind is a NEW row (the newest
  counts), so who said what and when is never lost. The paper line itself is never changed
  (``supplier_document_lines`` stays INSERT-only for the app). Posting books the received
  quantity and value; the paper quantity and value stay on the line, so the difference is the
  claim to the supplier.
"""

import sqlalchemy as sa
from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("supplier_documents") as b:
        b.add_column(sa.Column("review", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        "receiving_checks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("document_id", sa.String(36), sa.ForeignKey("supplier_documents.id"), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("received_qty_micro", sa.BigInteger(), nullable=False),
        sa.Column("received_net_cents", sa.BigInteger(), nullable=False),
        sa.Column("note", sa.String(200), nullable=True),
        sa.Column("checked_by", sa.String(64), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('ok', 'short', 'damaged', 'extra')", name="ck_receiving_check_status"),
        sa.CheckConstraint("received_qty_micro >= 0 AND received_net_cents >= 0", name="ck_receiving_check_nonneg"),
        sa.CheckConstraint("received_qty_micro > 0 OR received_net_cents = 0", name="ck_receiving_check_nothing_free"),
    )
    op.create_index("ix_receiving_checks_tenant_id", "receiving_checks", ["tenant_id"])
    op.create_index("ix_receiving_checks_document_id", "receiving_checks", ["document_id"])
    if op.get_bind().dialect.name == "postgresql":
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute("ALTER TABLE receiving_checks ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON receiving_checks USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT ON receiving_checks TO axar_app;
              GRANT USAGE, SELECT ON SEQUENCE receiving_checks_id_seq TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    op.drop_index("ix_receiving_checks_document_id", table_name="receiving_checks")
    op.drop_index("ix_receiving_checks_tenant_id", table_name="receiving_checks")
    op.drop_table("receiving_checks")
    with op.batch_alter_table("supplier_documents") as b:
        b.drop_column("review")
