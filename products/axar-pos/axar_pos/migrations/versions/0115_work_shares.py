"""What the working time was for (#415 W1). Append-only: a change is a new version, the working time itself is not touched."""
import sqlalchemy as sa
from alembic import op

revision = "0115"
down_revision = "0114"
branch_labels = None
depends_on = None

R, W = "people_work_share_revisions", "people_work_shares"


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
        sa.Column("series_id", sa.String(36), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("staff_id", sa.String(36), nullable=False),
        sa.Column("work_revision_id", sa.String(36), nullable=False),
        sa.Column("note", sa.String(300), nullable=False),
        sa.Column("request_key", sa.String(64), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "staff_id", "work_revision_id"],
                                ["people_work_revisions.tenant_id", "people_work_revisions.staff_id", "people_work_revisions.id"]),
        sa.UniqueConstraint("tenant_id", "id", name="uq_people_work_share_id"),
        sa.UniqueConstraint("tenant_id", "series_id", "revision", name="uq_people_work_share_revision"),
        sa.UniqueConstraint("tenant_id", "request_key", name="uq_people_work_share_request"),
        sa.CheckConstraint("revision >= 1", name="ck_people_work_share_revision"))
    _secured(R)
    op.create_table(
        W, sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("revision_id", sa.String(36), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("draft_id", sa.String(36), nullable=True),
        sa.Column("location_id", sa.Integer(), nullable=True),
        sa.Column("activity", sa.String(16), nullable=False),
        sa.Column("seconds", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "revision_id"], [f"{R}.tenant_id", f"{R}.id"]),
        sa.ForeignKeyConstraint(["tenant_id", "draft_id"], ["catering_drafts.tenant_id", "catering_drafts.id"]),
        sa.ForeignKeyConstraint(["tenant_id", "location_id"], ["locations.tenant_id", "locations.id"]),
        sa.UniqueConstraint("tenant_id", "revision_id", "position", name="uq_people_work_share_line"),
        sa.CheckConstraint("seconds > 0", name="ck_people_work_share_seconds"),
        sa.CheckConstraint("(kind = 'event' AND draft_id IS NOT NULL AND location_id IS NULL) OR "
                           "(kind IN ('sales_place','production','transport','administration') AND draft_id IS NULL AND location_id IS NOT NULL)",
                           name="ck_people_work_share_carrier"))
    _secured(W)


def downgrade() -> None:
    for table in (W, R):
        if op.get_bind().scalar(sa.text(f"SELECT count(*) FROM {table}")):
            raise RuntimeError("Working time is divided; retain database and approved backup")
    op.drop_table(W)
    op.drop_table(R)
