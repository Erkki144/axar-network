"""card_refunds: card refunds through the terminal adapter (#48 slice 2)

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-16

A card sale could not be refunded at all. ``card_refund_attempts`` records each
request to send money back to the card BEFORE the terminal is asked (its id is
the provider's idempotency key), so a lost answer is asked again and never
refunds twice; at most one open attempt per sale. ``mock_terminal_refunds`` is
the SIMULATED provider's own refund log (no real card processing).
"""

import sqlalchemy as sa
from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None

OPEN = "status IN ('sending', 'unknown', 'approved')"


def upgrade() -> None:
    op.create_table(
        "mock_terminal_refunds",
        sa.Column("refund_id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("payment_id", sa.String(36), nullable=False),
        sa.Column("amount_cents", sa.BigInteger(), nullable=False),
        sa.Column("result", sa.String(10), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_mock_terminal_refunds_tenant_id", "mock_terminal_refunds", ["tenant_id"])
    op.create_index("ix_mock_terminal_refunds_payment_id", "mock_terminal_refunds", ["payment_id"])
    op.create_table(
        "card_refund_attempts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("sale_id", sa.String(36), sa.ForeignKey("sales.id"), nullable=False),
        sa.Column("payment_id", sa.String(36), sa.ForeignKey("payments.id"), nullable=False),
        sa.Column("register_id", sa.Integer(), sa.ForeignKey("registers.id"), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("amount_cents", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("refund_id", sa.String(36), sa.ForeignKey("refunds.id"), nullable=True),
        sa.Column("cashier_id", sa.String(64), nullable=False),
        sa.Column("approved_by", sa.String(64), nullable=False),
        sa.Column("approver_role", sa.String(32), nullable=False),
        sa.Column("provider_ref", sa.String(64), nullable=True),
        sa.Column("detail", sa.String(300), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_card_refund_idempotency"),
    )
    op.create_index("ix_card_refund_attempts_tenant_id", "card_refund_attempts", ["tenant_id"])
    op.create_index("ix_card_refund_attempts_sale_id", "card_refund_attempts", ["sale_id"])
    op.create_index("uq_one_open_card_refund_per_sale", "card_refund_attempts", ["sale_id"], unique=True,
                    sqlite_where=sa.text(OPEN), postgresql_where=sa.text(OPEN))
    if op.get_bind().dialect.name == "postgresql":
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        for table, privs in (("mock_terminal_refunds", "SELECT, INSERT"),
                             ("card_refund_attempts", "SELECT, INSERT, UPDATE")):
            op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT ON mock_terminal_refunds TO axar_app;
              GRANT SELECT, INSERT, UPDATE ON card_refund_attempts TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    op.drop_index("uq_one_open_card_refund_per_sale", table_name="card_refund_attempts")
    op.drop_index("ix_card_refund_attempts_sale_id", table_name="card_refund_attempts")
    op.drop_index("ix_card_refund_attempts_tenant_id", table_name="card_refund_attempts")
    op.drop_table("card_refund_attempts")
    op.drop_index("ix_mock_terminal_refunds_payment_id", table_name="mock_terminal_refunds")
    op.drop_index("ix_mock_terminal_refunds_tenant_id", table_name="mock_terminal_refunds")
    op.drop_table("mock_terminal_refunds")
