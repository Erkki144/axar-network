"""bank_line_decisions: what a person did with bank money no invoice took by itself (F106, 26.12)

Additive and append-only: imported statement lines never change. 0053, 0054, 0056-0060 and 0063
belong to open pull requests; whichever merges later re-points its down_revision (docs/MIGRATIONS.md).
"""

import sqlalchemy as sa
from alembic import op

revision = "0061"
down_revision = "0065"
branch_labels = None
depends_on = None

INDEXED = ("tenant_id", "invoice_id")


def upgrade() -> None:
    op.create_table(
        "bank_line_decisions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("bank_transaction_id", sa.Integer(), sa.ForeignKey("bank_transactions.id"), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("invoice_id", sa.String(36), sa.ForeignKey("customer_invoices.id"), nullable=True),
        sa.Column("amount_cents", sa.BigInteger(), nullable=False),
        sa.Column("note", sa.String(200), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("(kind = 'invoice' AND invoice_id IS NOT NULL AND amount_cents > 0) OR "
                           "(kind = 'closed' AND invoice_id IS NULL AND amount_cents = 0)",
                           name="ck_bank_line_decision_kind"),
        sa.UniqueConstraint("bank_transaction_id", "seq", name="uq_bank_line_decision_seq"),
        sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_bank_line_decision_key"),
    )
    for col in INDEXED:
        op.create_index(f"ix_bank_line_decisions_{col}", "bank_line_decisions", [col])
    op.execute("ALTER TABLE bank_line_decisions ENABLE ROW LEVEL SECURITY")
    policy = "tenant_id = current_setting('app.tenant_id', true)"
    op.execute(f"CREATE POLICY tenant_isolation ON bank_line_decisions USING ({policy}) WITH CHECK ({policy})")
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
          GRANT SELECT, INSERT ON bank_line_decisions TO axar_app;
          GRANT USAGE, SELECT ON SEQUENCE bank_line_decisions_id_seq TO axar_app;
        END IF;
      END $$""")


def downgrade() -> None:
    op.drop_table("bank_line_decisions")
