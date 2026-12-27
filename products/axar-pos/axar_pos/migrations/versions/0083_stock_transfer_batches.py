"""Ordered atomic transfer batch evidence; provisional local parent 0080."""
import sqlalchemy as sa
from alembic import op
revision="0083"
down_revision="0080"
branch_labels=None
depends_on=None


def upgrade():
    op.create_table("stock_transfer_batches",
        sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),nullable=False),
        sa.Column("request_key",sa.String(64),nullable=False),
        sa.Column("request_hash",sa.String(64),nullable=False),
        sa.Column("preview_hash",sa.String(64),nullable=False),
        sa.Column("evidence_json",sa.Text(),nullable=False),
        sa.Column("created_by",sa.String(64),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint("tenant_id","request_key",name="uq_stock_transfer_batch_request"),
        sa.CheckConstraint("length(request_hash)=64 AND length(preview_hash)=64",name="ck_transfer_batch_hash"))
    op.create_index("ix_stock_transfer_batches_tenant_id","stock_transfer_batches",["tenant_id"])
    if op.get_bind().dialect.name=="postgresql":
        p="tenant_id = current_setting('app.tenant_id', true)"
        op.execute("ALTER TABLE stock_transfer_batches ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON stock_transfer_batches USING ({p}) WITH CHECK ({p})")
        op.execute("DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN "
                   "GRANT SELECT, INSERT ON stock_transfer_batches TO axar_app; END IF; END $$")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM stock_transfer_batches")):
        raise RuntimeError("Transfer batch evidence exists; retain database and approved backup")
    op.drop_table("stock_transfer_batches")
