"""Owner-controlled scoped PEOPLE operational rights and immutable history."""
import sqlalchemy as sa
from alembic import op
revision="0094"
down_revision="0093"
branch_labels=None
depends_on=None

def upgrade():
    t="people_access_revisions"
    op.create_table(t,sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),nullable=False),
        sa.Column("staff_id",sa.String(36),nullable=False),
        sa.Column("revision",sa.Integer(),nullable=False),
        sa.Column("scope_hash",sa.String(64),nullable=False),
        sa.Column("rules_json",sa.Text(),nullable=False),
        sa.Column("invalidated",sa.Boolean(),nullable=False),
        sa.Column("note",sa.String(300),nullable=False),
        sa.Column("request_key",sa.String(64),nullable=False),
        sa.Column("request_hash",sa.String(64),nullable=False),
        sa.Column("created_by",sa.String(64),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.ForeignKeyConstraint(["tenant_id","staff_id"],["staff.tenant_id","staff.id"]),
        sa.UniqueConstraint("tenant_id","staff_id","revision",name="uq_people_access_revision"),
        sa.UniqueConstraint("tenant_id","request_key",name="uq_people_access_request"),
        sa.CheckConstraint("revision >= 1",name="ck_people_access_revision"))
    op.create_index("ix_people_access_revisions_tenant_id",t,["tenant_id"])
    if op.get_bind().dialect.name=="postgresql":
        p="tenant_id = current_setting('app.tenant_id', true)"
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {t} USING ({p}) WITH CHECK ({p})")
        op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN GRANT SELECT, INSERT ON {t} TO axar_app; END IF; END $$")

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM people_access_revisions")):
        raise RuntimeError("PEOPLE access decision evidence exists; retain database and approved backup")
    op.drop_table("people_access_revisions")
