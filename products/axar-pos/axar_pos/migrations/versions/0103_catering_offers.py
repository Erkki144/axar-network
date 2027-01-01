"""Client offers of catering and what became of them (CAT-3). Append-only: a change is a new version."""
import sqlalchemy as sa
from alembic import op

revision = "0103"
down_revision = "0102"
branch_labels = None
depends_on = None

R, M = "catering_offer_revisions", "catering_offer_marks"


def _secured(table: str) -> None:
    op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])
    if op.get_bind().dialect.name == "postgresql":
        p = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({p}) WITH CHECK ({p})")
        op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') "
                   f"THEN GRANT SELECT, INSERT ON {table} TO axar_app; END IF; END $$")


def upgrade() -> None:
    op.create_table(
        R, sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("offer_id", sa.String(36), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("number", sa.String(20), nullable=False),
        sa.Column("location_id", sa.Integer(), nullable=False),
        sa.Column("valid_until", sa.Date(), nullable=False),
        sa.Column("change_reason", sa.String(200), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("request_key", sa.String(64), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "location_id"], ["locations.tenant_id", "locations.id"]),
        sa.UniqueConstraint("tenant_id", "offer_id", "revision", name="uq_catering_offer_revision"),
        sa.UniqueConstraint("tenant_id", "number", "revision", name="uq_catering_offer_number"),
        sa.UniqueConstraint("tenant_id", "request_key", name="uq_catering_offer_request"),
        sa.CheckConstraint("revision >= 1", name="ck_catering_offer_revision"))
    _secured(R)
    op.create_table(
        M, sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("offer_id", sa.String(36), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("on_date", sa.Date(), nullable=False),
        sa.Column("draft_id", sa.String(36), nullable=True),
        sa.Column("person", sa.String(200), nullable=False),
        sa.Column("note", sa.String(200), nullable=False),
        sa.Column("request_key", sa.String(64), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "offer_id", "revision"], [f"{R}.tenant_id", f"{R}.offer_id", f"{R}.revision"]),
        sa.UniqueConstraint("tenant_id", "offer_id", "seq", name="uq_catering_offer_mark"),
        sa.UniqueConstraint("tenant_id", "request_key", name="uq_catering_offer_mark_request"),
        sa.CheckConstraint("kind IN ('sent', 'accepted', 'declined')", name="ck_catering_offer_mark_kind"),
        sa.CheckConstraint("(kind = 'accepted') = (draft_id IS NOT NULL)", name="ck_catering_offer_mark_choice"))
    _secured(M)


def downgrade() -> None:
    for table in (M, R):
        if op.get_bind().scalar(sa.text(f"SELECT count(*) FROM {table}")):
            raise RuntimeError("Catering offers exist; retain database and approved backup")
    op.drop_table(M)
    op.drop_table(R)
