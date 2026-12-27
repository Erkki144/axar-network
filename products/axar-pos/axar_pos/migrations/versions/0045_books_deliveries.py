"""Frozen accounting journal and durable readback proof (issue #4)."""

import sqlalchemy as sa
from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "books_deliveries",
        sa.Column("export_id", sa.Integer(), sa.ForeignKey("export_queue.id"), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("company", sa.String(128), nullable=False),
        sa.Column("source_hash", sa.String(64), nullable=False),
        sa.Column("journal", sa.Text(), nullable=False),
        sa.Column("receipt_id", sa.String(128), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("provider", "company", "receipt_id", name="uq_books_provider_receipt"),
        sa.CheckConstraint("(receipt_id IS NULL) = (verified_at IS NULL)", name="ck_books_receipt_timestamp"),
    )
    op.create_index("ix_books_deliveries_tenant_id", "books_deliveries", ["tenant_id"])
    if op.get_bind().dialect.name == "postgresql":
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute("ALTER TABLE books_deliveries ENABLE ROW LEVEL SECURITY")
        export_scope = ("EXISTS (SELECT 1 FROM export_queue q WHERE q.id = export_id "
                        "AND q.tenant_id = books_deliveries.tenant_id AND q.destination = 'books')")
        op.execute(f"CREATE POLICY tenant_isolation ON books_deliveries USING ({policy}) "
                   f"WITH CHECK ({policy} AND {export_scope})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT, UPDATE (receipt_id, verified_at) ON books_deliveries TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    # Preserve the older schema, but never leave a green flag without its proof.
    op.execute("""UPDATE export_queue SET status = 'pending', receipt_id = NULL
                  WHERE destination = 'books' AND id IN (
                    SELECT export_id FROM books_deliveries WHERE receipt_id IS NOT NULL
                  )""")
    op.drop_table("books_deliveries")
