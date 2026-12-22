"""AI proposals (ADR-0007, CORE protocol P0, issue #60)

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-07

* ai_proposals: typed actions an AI agent proposes. Executed only when a
  person approves the exact payload hash; the server then runs the ordinary
  domain command as that person (axar_pos/proposals.py). No money, no stock.
  The app role may INSERT and UPDATE (the one-time decision), never DELETE.
"""

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_proposals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("intent", sa.String(40), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("observed_hash", sa.String(64), nullable=False),
        sa.Column("agent", sa.String(64), nullable=False),
        sa.Column("idempotency_key", sa.String(80), nullable=False),
        sa.Column("rationale", sa.String(500), nullable=True),
        sa.Column("source_ref", sa.String(100), nullable=True),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_by", sa.String(64), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.String(200), nullable=True),
        sa.Column("result_ref", sa.String(64), nullable=True),
        sa.UniqueConstraint("tenant_id", "agent", "idempotency_key", name="uq_ai_proposal_key"),
    )
    op.create_index("ix_ai_proposals_tenant_id", "ai_proposals", ["tenant_id"])
    op.create_index("ix_ai_proposals_status", "ai_proposals", ["tenant_id", "status", "created_at"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE ai_proposals ENABLE ROW LEVEL SECURITY")
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute(f"CREATE POLICY tenant_isolation ON ai_proposals USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT, UPDATE ON ai_proposals TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    op.drop_index("ix_ai_proposals_status", table_name="ai_proposals")
    op.drop_index("ix_ai_proposals_tenant_id", table_name="ai_proposals")
    op.drop_table("ai_proposals")
