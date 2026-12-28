"""One reviewed raw time source and linked draft attendance."""
import sqlalchemy as sa
from alembic import op
revision="0090"
down_revision="0089"
branch_labels=None
depends_on=None

def upgrade():
    t="people_punch_reviews"
    op.create_table(t,sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),nullable=False),
        sa.Column("staff_id",sa.String(36),nullable=False),
        sa.Column("source_id",sa.String(36),nullable=False),
        sa.Column("source_hash",sa.String(64),nullable=False),
        sa.Column("outcome",sa.String(24),nullable=False),
        sa.Column("work_revision_id",sa.String(36),nullable=True),
        sa.Column("note",sa.String(300),nullable=False),
        sa.Column("request_key",sa.String(64),nullable=False),
        sa.Column("request_hash",sa.String(64),nullable=False),
        sa.Column("created_by",sa.String(64),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.ForeignKeyConstraint(["tenant_id","staff_id","source_id"],["people_punch_observations.tenant_id","people_punch_observations.staff_id","people_punch_observations.id"]),
        sa.ForeignKeyConstraint(["tenant_id","staff_id","work_revision_id"],["people_work_revisions.tenant_id","people_work_revisions.staff_id","people_work_revisions.id"]),
        sa.UniqueConstraint("tenant_id","source_id",name="uq_people_punch_review_source"),
        sa.UniqueConstraint("tenant_id","request_key",name="uq_people_punch_review_request"),
        sa.CheckConstraint("(outcome='attendance_draft' AND work_revision_id IS NOT NULL) OR (outcome='held_explained' AND work_revision_id IS NULL)",name="ck_people_punch_review_outcome"))
    op.create_index("ix_people_punch_reviews_tenant_id",t,["tenant_id"])
    if op.get_bind().dialect.name=="postgresql":
        p="tenant_id = current_setting('app.tenant_id', true)"
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {t} USING ({p}) WITH CHECK ({p})")
        op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN GRANT SELECT, INSERT ON {t} TO axar_app; END IF; END $$")

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM people_punch_reviews")):
        raise RuntimeError("Raw time review evidence exists; retain database and approved backup")
    op.drop_table("people_punch_reviews")
