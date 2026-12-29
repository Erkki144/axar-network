"""supplier_credits, supplier_credit_lines: the credit note that settles goods sent back or never delivered

Additive. A thing owed is settled by one live credit note (partial unique index). A credit note is never
rewritten: one written down wrong is taken back (cancelled_at, active = false) and stays readable.

Downgrade refuses while a credit note exists: it is a supplier's paper and stands nowhere else.
"""

import sqlalchemy as sa
from alembic import op

revision = "0078"
down_revision = "0077"
branch_labels = None
depends_on = None

TABLES = ("supplier_credits", "supplier_credit_lines")


def upgrade() -> None:
    op.create_table(
        "supplier_credits",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("supplier_id", sa.Integer(), sa.ForeignKey("suppliers.id"), nullable=False),
        sa.Column("credit_no", sa.String(64), nullable=False),
        sa.Column("credit_date", sa.Date(), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cancelled_by", sa.String(64), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("uq_supplier_credit_no", "supplier_credits", ["tenant_id", "supplier_id", "credit_no"], unique=True,
                    postgresql_where=sa.text("cancelled_at IS NULL"), sqlite_where=sa.text("cancelled_at IS NULL"))
    op.create_table(
        "supplier_credit_lines",
        sa.Column("credit_id", sa.Integer(), sa.ForeignKey("supplier_credits.id"), primary_key=True),
        sa.Column("line_no", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("document_id", sa.String(36), sa.ForeignKey("supplier_documents.id"), nullable=False),
        sa.Column("item_id", sa.Integer(), sa.ForeignKey("items.id"), nullable=False),
        sa.Column("qty_micro", sa.BigInteger(), nullable=False),
        sa.Column("owed_cents", sa.BigInteger(), nullable=False),
        sa.Column("stock_cents", sa.BigInteger(), nullable=True),
        sa.Column("net_cents", sa.BigInteger(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.CheckConstraint("net_cents > 0", name="ck_supplier_credit_amount"),
    )
    op.create_index("uq_supplier_credit_source", "supplier_credit_lines", ["tenant_id", "source"], unique=True,
                    postgresql_where=sa.text("active"), sqlite_where=sa.text("active"))
    if op.get_bind().dialect.name == "postgresql":
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        for t in TABLES:
            op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
            op.execute(f"CREATE POLICY tenant_isolation ON {t} USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT ON supplier_credits, supplier_credit_lines TO axar_app;
              GRANT UPDATE (cancelled_by, cancelled_at) ON supplier_credits TO axar_app;
              GRANT UPDATE (active) ON supplier_credit_lines TO axar_app;
              GRANT USAGE, SELECT ON SEQUENCE supplier_credits_id_seq TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM supplier_credits")):
        raise RuntimeError("a supplier's credit note exists; downgrading would forget it")
    op.drop_table("supplier_credit_lines")
    op.drop_table("supplier_credits")
