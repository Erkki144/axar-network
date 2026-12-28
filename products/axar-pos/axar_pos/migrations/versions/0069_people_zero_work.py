"""Explicit zero-work evidence for closed/off-season places."""
import sqlalchemy as sa
from alembic import op
revision="0069"
down_revision="0068"
branch_labels=None
depends_on=None

def upgrade():
    t="people_zero_work_reviews"
    op.create_table(t,sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),nullable=False),
        sa.Column("location_id",sa.Integer(),nullable=False),sa.Column("business_date",sa.Date(),nullable=False),
        sa.Column("revision",sa.Integer(),nullable=False),sa.Column("status",sa.String(10),nullable=False),
        sa.Column("no_allocated_labour",sa.Boolean(),nullable=False),
        sa.Column("reason",sa.String(300),nullable=False),sa.Column("request_key",sa.String(64),nullable=False),
        sa.Column("request_hash",sa.String(64),nullable=False),sa.Column("created_by",sa.String(64),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.ForeignKeyConstraint(["tenant_id","location_id"],["locations.tenant_id","locations.id"]),
        sa.UniqueConstraint("tenant_id","location_id","business_date","revision",name="uq_people_zero_work_revision"),
        sa.UniqueConstraint("tenant_id","request_key",name="uq_people_zero_work_request"),
        sa.CheckConstraint("revision >= 1 AND status IN ('declared','withdrawn')",name="ck_people_zero_work_state"))
    op.create_index(f"ix_{t}_tenant_id",t,["tenant_id"])
    if op.get_bind().dialect.name=="postgresql":
        p="tenant_id = current_setting('app.tenant_id', true)"
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {t} USING ({p}) WITH CHECK ({p})")
        op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN GRANT SELECT, INSERT ON {t} TO axar_app; END IF; END $$")

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM people_zero_work_reviews")):
        raise RuntimeError("Zero-work review evidence exists; retain database and approved backup")
    op.drop_table("people_zero_work_reviews")
