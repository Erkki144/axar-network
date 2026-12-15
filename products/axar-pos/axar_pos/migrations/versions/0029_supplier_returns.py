"""supplier_returns: the return note of goods sent back to a supplier (button audit G8, 14.12)

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-14

The return endpoint accepted a return note number and dropped it, and the same return sent
twice (double click, retry after a lost answer) took the goods off the stock twice. Append-only
record of each return: the number is kept and (document, number, item) is unique, so the same
return again is recognised and moves nothing.
"""

import sqlalchemy as sa
from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "supplier_returns",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("document_id", sa.String(36), sa.ForeignKey("supplier_documents.id"), nullable=False),
        sa.Column("return_no", sa.String(64), nullable=False),
        sa.Column("item_id", sa.Integer(), sa.ForeignKey("items.id"), nullable=False),
        sa.Column("qty_micro", sa.BigInteger(), nullable=False),
        sa.Column("value_cents", sa.BigInteger(), nullable=False),
        sa.Column("ref_line", sa.Integer(), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("returned_by", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "document_id", "return_no", "item_id", name="uq_supplier_return"),
    )
    op.create_index("ix_supplier_returns_tenant_id", "supplier_returns", ["tenant_id"])
    op.create_index("ix_supplier_returns_document_id", "supplier_returns", ["document_id"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE supplier_returns ENABLE ROW LEVEL SECURITY")
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute(f"CREATE POLICY tenant_isolation ON supplier_returns USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT ON supplier_returns TO axar_app;
              GRANT USAGE, SELECT ON SEQUENCE supplier_returns_id_seq TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    op.drop_index("ix_supplier_returns_document_id", table_name="supplier_returns")
    op.drop_index("ix_supplier_returns_tenant_id", table_name="supplier_returns")
    op.drop_table("supplier_returns")
