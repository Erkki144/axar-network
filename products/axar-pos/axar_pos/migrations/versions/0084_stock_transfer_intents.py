"""Preserve an unposted, exact transfer intent for safe retry across reload."""
import sqlalchemy as sa
from alembic import op
revision="0084"
down_revision="0083"
branch_labels=None
depends_on=None


def upgrade():
    op.create_table("stock_transfer_intents",
        sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),primary_key=True),
        sa.Column("request_key",sa.String(64),primary_key=True),
        sa.Column("request_hash",sa.String(64),nullable=False),
        sa.Column("preview_hash",sa.String(64),nullable=False),
        sa.Column("plan_json",sa.Text(),nullable=False),
        sa.Column("preview_json",sa.Text(),nullable=False),
        sa.Column("created_by",sa.String(64),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.CheckConstraint("length(request_hash)=64 AND length(preview_hash)=64",name="ck_transfer_intent_hash"))
    if op.get_bind().dialect.name=="postgresql":
        p="tenant_id = current_setting('app.tenant_id', true)"
        op.execute("ALTER TABLE stock_transfer_intents ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON stock_transfer_intents USING ({p}) WITH CHECK ({p})")
        op.execute("DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN "
                   "GRANT SELECT, INSERT ON stock_transfer_intents TO axar_app; END IF; END $$")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM stock_transfer_intents")):
        raise RuntimeError("Prepared transfer intent evidence exists; retain database and approved backup")
    op.drop_table("stock_transfer_intents")
