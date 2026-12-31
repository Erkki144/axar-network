"""What an event really cost beside work and goods (#415 W2). Append-only: a mistake is taken back by a row of its own."""
import sqlalchemy as sa
from alembic import op

revision = "0116"
down_revision = "0115"
branch_labels = None
depends_on = None

T = "catering_cost_entries"


def upgrade() -> None:
    op.create_table(
        T, sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("draft_id", sa.String(36), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("cost_date", sa.Date(), nullable=False),
        sa.Column("source", sa.String(200), nullable=False),
        sa.Column("reverses_id", sa.String(36), nullable=True),
        sa.Column("request_key", sa.String(64), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "draft_id"], ["catering_drafts.tenant_id", "catering_drafts.id"]),
        sa.ForeignKeyConstraint(["tenant_id", "draft_id", "kind", "reverses_id"],
                                [f"{T}.tenant_id", f"{T}.draft_id", f"{T}.kind", f"{T}.id"]),
        sa.UniqueConstraint("tenant_id", "draft_id", "kind", "id", name="uq_catering_cost_entry"),
        sa.UniqueConstraint("tenant_id", "reverses_id", name="uq_catering_cost_reversal"),
        sa.UniqueConstraint("tenant_id", "request_key", name="uq_catering_cost_request"),
        sa.CheckConstraint("kind IN ('transport','rental','packaging','other','overhead')", name="ck_catering_cost_kind"),
        sa.CheckConstraint("(reverses_id IS NULL AND amount_cents >= 0) OR (reverses_id IS NOT NULL AND amount_cents <= 0)",
                           name="ck_catering_cost_amount"))
    op.create_index(f"ix_{T}_tenant_id", T, ["tenant_id"])
    op.create_index(f"ix_{T}_event", T, ["tenant_id", "draft_id"])
    if op.get_bind().dialect.name == "postgresql":
        p = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute(f"ALTER TABLE {T} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {T} USING ({p}) WITH CHECK ({p})")
        op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') "
                   f"THEN GRANT SELECT, INSERT ON {T} TO axar_app; END IF; END $$")


def downgrade() -> None:
    if op.get_bind().scalar(sa.text(f"SELECT count(*) FROM {T}")):
        raise RuntimeError("Costs of events are written; retain database and approved backup")
    op.drop_table(T)
