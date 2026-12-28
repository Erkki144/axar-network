"""Append-only internal catering draft event and estimate revisions (C1b)."""
import sqlalchemy as sa
from alembic import op

revision="0100"
down_revision="0099"
branch_labels=None
depends_on=None


def upgrade():
    d="catering_drafts";r="catering_draft_revisions"
    op.create_table(d,sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),nullable=False),
        sa.Column("location_id",sa.Integer(),nullable=False),
        sa.Column("warehouse_id",sa.Integer(),nullable=False),
        sa.Column("created_by",sa.String(64),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.ForeignKeyConstraint(["tenant_id","location_id"],["locations.tenant_id","locations.id"]),
        sa.ForeignKeyConstraint(["tenant_id","warehouse_id"],["warehouses.tenant_id","warehouses.id"]),
        sa.UniqueConstraint("tenant_id","id",name="uq_catering_draft_scope"))
    op.create_table(r,sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),nullable=False),
        sa.Column("draft_id",sa.String(36),nullable=False),
        sa.Column("revision",sa.Integer(),nullable=False),
        sa.Column("title",sa.String(160),nullable=False),
        sa.Column("title_search",sa.String(500),nullable=False),
        sa.Column("event_date",sa.Date(),nullable=False),
        sa.Column("payload_json",sa.Text(),nullable=False),
        sa.Column("payload_hash",sa.String(64),nullable=False),
        sa.Column("request_key",sa.String(64),nullable=False),
        sa.Column("request_hash",sa.String(64),nullable=False),
        sa.Column("created_by",sa.String(64),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.ForeignKeyConstraint(["tenant_id","draft_id"],[d+".tenant_id",d+".id"]),
        sa.UniqueConstraint("tenant_id","draft_id","revision",name="uq_catering_draft_revision"),
        sa.UniqueConstraint("tenant_id","request_key",name="uq_catering_draft_request"),
        sa.CheckConstraint("revision >= 1",name="ck_catering_draft_revision"))
    for t in (d,r):
        op.create_index(f"ix_{t}_tenant_id",t,["tenant_id"])
        if op.get_bind().dialect.name=="postgresql":
            p="tenant_id = current_setting('app.tenant_id', true)"
            op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
            op.execute(f"CREATE POLICY tenant_isolation ON {t} USING ({p}) WITH CHECK ({p})")
            op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN GRANT SELECT, INSERT ON {t} TO axar_app; END IF; END $$")


def downgrade():
    for t in ("catering_draft_revisions","catering_drafts"):
        if op.get_bind().scalar(sa.text(f"SELECT count(*) FROM {t}")):
            raise RuntimeError("Catering draft evidence exists; retain database and approved backup")
        op.drop_table(t)
