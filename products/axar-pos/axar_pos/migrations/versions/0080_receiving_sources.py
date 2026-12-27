"""Private, immutable source evidence for explicitly reviewed delivery drafts.

Local development parent 0070; integrate after reserved Claude 0079.
"""
import sqlalchemy as sa
from alembic import op

revision = "0080"
down_revision = "0070"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("uq_supplier_document_tenant_id", "supplier_documents", ["tenant_id", "id"], unique=True)
    op.create_table(
        "receiving_sources",
        sa.Column("document_id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("source_sha256", sa.String(64), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("media_type", sa.String(32), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("evidence_json", sa.Text(), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "document_id"], ["supplier_documents.tenant_id", "supplier_documents.id"],
                                name="fk_receiving_source_document_tenant"),
        sa.UniqueConstraint("tenant_id", "source_sha256", name="uq_receiving_source_hash"),
        sa.CheckConstraint("length(source_sha256) = 64 AND length(request_hash) = 64", name="ck_receiving_source_digest"),
        sa.CheckConstraint("size_bytes BETWEEN 1 AND 8388608 AND length(content) = size_bytes", name="ck_receiving_source_size"),
        sa.CheckConstraint("media_type IN ('image/png','image/jpeg','application/pdf')", name="ck_receiving_source_type"),
    )
    op.create_index("ix_receiving_sources_tenant_id", "receiving_sources", ["tenant_id"])
    if op.get_bind().dialect.name == "postgresql":
        p = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute("ALTER TABLE receiving_sources ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON receiving_sources USING ({p}) WITH CHECK ({p})")
        op.execute("DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN "
                   "GRANT SELECT, INSERT ON receiving_sources TO axar_app; END IF; END $$")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM receiving_sources")):
        raise RuntimeError("Original source evidence exists; retain database and approved backup")
    op.drop_table("receiving_sources")
    op.drop_index("uq_supplier_document_tenant_id", table_name="supplier_documents")
