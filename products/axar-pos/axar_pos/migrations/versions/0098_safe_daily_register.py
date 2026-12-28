"""SAFE publication and immutable actual online daily observation."""
import sqlalchemy as sa
from alembic import op
revision="0098"
down_revision="0097"
branch_labels=None
depends_on=None

def upgrade():
    p="safe_publications";o="safe_observations"
    op.create_table(p,sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),nullable=False),
        sa.Column("document_id",sa.String(36),nullable=False),
        sa.Column("location_id",sa.Integer(),nullable=False),
        sa.Column("source_revision",sa.Integer(),nullable=False),
        sa.Column("effective_day",sa.Date(),nullable=False),
        sa.Column("payload_enc",sa.Text(),nullable=False),
        sa.Column("payload_hash",sa.String(64),nullable=False),
        sa.Column("request_key",sa.String(64),nullable=False),
        sa.Column("request_hash",sa.String(64),nullable=False),
        sa.Column("created_by",sa.String(64),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.ForeignKeyConstraint(["tenant_id","document_id","source_revision"],["safe_form_revisions.tenant_id","safe_form_revisions.document_id","safe_form_revisions.revision"]),
        sa.ForeignKeyConstraint(["tenant_id","location_id"],["locations.tenant_id","locations.id"]),
        sa.UniqueConstraint("tenant_id","id",name="uq_safe_publication_scope"),
        sa.UniqueConstraint("tenant_id","document_id","effective_day",name="uq_safe_publication_day"),
        sa.UniqueConstraint("tenant_id","request_key",name="uq_safe_publication_request"))
    op.create_table(o,sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),nullable=False),
        sa.Column("publication_id",sa.String(36),nullable=False),
        sa.Column("field_index",sa.Integer(),nullable=False),
        sa.Column("business_day",sa.Date(),nullable=False),
        sa.Column("outcome",sa.String(16),nullable=False),
        sa.Column("value_enc",sa.Text(),nullable=False),
        sa.Column("value_hash",sa.String(64),nullable=False),
        sa.Column("request_key",sa.String(64),nullable=False),
        sa.Column("request_hash",sa.String(64),nullable=False),
        sa.Column("recorded_by",sa.String(36),nullable=False),
        sa.Column("observed_at",sa.DateTime(timezone=True),nullable=False),
        sa.ForeignKeyConstraint(["tenant_id","publication_id"],[p+".tenant_id",p+".id"]),
        sa.ForeignKeyConstraint(["tenant_id","recorded_by"],["staff.tenant_id","staff.id"]),
        sa.UniqueConstraint("tenant_id","publication_id","business_day","field_index",name="uq_safe_observation_daily"),
        sa.UniqueConstraint("tenant_id","request_key",name="uq_safe_observation_request"),
        sa.CheckConstraint("field_index >= 0 AND field_index < 200 AND outcome IN ('pass','deviation','recorded')",name="ck_safe_observation"))
    for t in (p,o):
        op.create_index(f"ix_{t}_tenant_id",t,["tenant_id"])
        if op.get_bind().dialect.name=="postgresql":
            policy="tenant_id = current_setting('app.tenant_id', true)"
            op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
            op.execute(f"CREATE POLICY tenant_isolation ON {t} USING ({policy}) WITH CHECK ({policy})")
            op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN GRANT SELECT, INSERT ON {t} TO axar_app; END IF; END $$")

def downgrade():
    for t in ("safe_observations","safe_publications"):
        if op.get_bind().scalar(sa.text(f"SELECT count(*) FROM {t}")):
            raise RuntimeError("SAFE operational evidence exists; retain database and approved backup")
        op.drop_table(t)
