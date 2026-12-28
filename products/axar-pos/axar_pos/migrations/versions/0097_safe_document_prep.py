"""Private SAFE source document and candidate form versions, not active plans."""
import sqlalchemy as sa
from alembic import op
revision="0097"
down_revision="0095"
branch_labels=None
depends_on=None

def upgrade():
    d="safe_documents";r="safe_form_revisions"
    op.create_table(d,sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),nullable=False),
        sa.Column("location_id",sa.Integer(),nullable=False),
        sa.Column("sha256",sa.String(64),nullable=False),
        sa.Column("media_type",sa.String(100),nullable=False),
        sa.Column("size_bytes",sa.Integer(),nullable=False),
        sa.Column("metadata_enc",sa.Text(),nullable=False),
        sa.Column("original_enc",sa.Text(),nullable=False),
        sa.Column("request_key",sa.String(64),nullable=False),
        sa.Column("request_hash",sa.String(64),nullable=False),
        sa.Column("created_by",sa.String(64),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.ForeignKeyConstraint(["tenant_id","location_id"],["locations.tenant_id","locations.id"]),
        sa.UniqueConstraint("tenant_id","id",name="uq_safe_document_scope"),
        sa.UniqueConstraint("tenant_id","location_id","sha256",name="uq_safe_document_original"),
        sa.UniqueConstraint("tenant_id","request_key",name="uq_safe_document_request"),
        sa.CheckConstraint("size_bytes > 0 AND size_bytes <= 8388608",name="ck_safe_document_size"))
    op.create_table(r,sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),nullable=False),
        sa.Column("document_id",sa.String(36),nullable=False),
        sa.Column("revision",sa.Integer(),nullable=False),
        sa.Column("payload_enc",sa.Text(),nullable=False),
        sa.Column("payload_hash",sa.String(64),nullable=False),
        sa.Column("request_key",sa.String(64),nullable=False),
        sa.Column("request_hash",sa.String(64),nullable=False),
        sa.Column("created_by",sa.String(64),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.ForeignKeyConstraint(["tenant_id","document_id"],[d+".tenant_id",d+".id"]),
        sa.UniqueConstraint("tenant_id","document_id","revision",name="uq_safe_form_revision"),
        sa.UniqueConstraint("tenant_id","request_key",name="uq_safe_form_request"),
        sa.CheckConstraint("revision >= 1",name="ck_safe_form_revision"))
    for t in (d,r):
        op.create_index(f"ix_{t}_tenant_id",t,["tenant_id"])
        if op.get_bind().dialect.name=="postgresql":
            p="tenant_id = current_setting('app.tenant_id', true)"
            op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
            op.execute(f"CREATE POLICY tenant_isolation ON {t} USING ({p}) WITH CHECK ({p})")
            op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN GRANT SELECT, INSERT ON {t} TO axar_app; END IF; END $$")

def downgrade():
    for t in ("safe_form_revisions","safe_documents"):
        if op.get_bind().scalar(sa.text(f"SELECT count(*) FROM {t}")):
            raise RuntimeError("SAFE source evidence exists; retain database and approved backup")
        op.drop_table(t)
