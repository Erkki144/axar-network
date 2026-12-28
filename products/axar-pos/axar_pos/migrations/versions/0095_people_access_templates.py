"""Owner-configured PEOPLE access templates; applying is not automatic."""
import sqlalchemy as sa
from alembic import op
revision="0095"
down_revision="0094"
branch_labels=None
depends_on=None

def upgrade():
    h="people_access_templates";r="people_access_template_revisions"
    op.create_table(h,sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),nullable=False),
        sa.Column("name",sa.String(100),nullable=False),sa.Column("name_key",sa.String(200),nullable=False),
        sa.Column("revision",sa.Integer(),nullable=False),sa.Column("active",sa.Boolean(),nullable=False),
        sa.UniqueConstraint("tenant_id","id",name="uq_people_access_template_id"),
        sa.UniqueConstraint("tenant_id","name_key",name="uq_people_access_template_name"),
        sa.CheckConstraint("revision >= 1",name="ck_people_access_template_revision"))
    op.create_table(r,sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),nullable=False),
        sa.Column("template_id",sa.String(36),nullable=False),sa.Column("revision",sa.Integer(),nullable=False),
        sa.Column("name",sa.String(100),nullable=False),sa.Column("active",sa.Boolean(),nullable=False),
        sa.Column("values_json",sa.Text(),nullable=False),
        sa.Column("request_key",sa.String(64),nullable=False),sa.Column("request_hash",sa.String(64),nullable=False),
        sa.Column("created_by",sa.String(64),nullable=False),sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.ForeignKeyConstraint(["tenant_id","template_id"],[h+".tenant_id",h+".id"]),
        sa.UniqueConstraint("tenant_id","template_id","revision",name="uq_people_access_template_history"),
        sa.UniqueConstraint("tenant_id","request_key",name="uq_people_access_template_request"),
        sa.CheckConstraint("revision >= 1",name="ck_people_access_template_history"))
    for t,grants in ((h,"SELECT, INSERT, UPDATE"),(r,"SELECT, INSERT")):
        op.create_index(f"ix_{t}_tenant_id",t,["tenant_id"])
        if op.get_bind().dialect.name=="postgresql":
            p="tenant_id = current_setting('app.tenant_id', true)"
            op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
            op.execute(f"CREATE POLICY tenant_isolation ON {t} USING ({p}) WITH CHECK ({p})")
            op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN GRANT {grants} ON {t} TO axar_app; END IF; END $$")

def downgrade():
    for t in ("people_access_template_revisions","people_access_templates"):
        if op.get_bind().scalar(sa.text(f"SELECT count(*) FROM {t}")):
            raise RuntimeError("PEOPLE access template evidence exists; retain database and approved backup")
        op.drop_table(t)
