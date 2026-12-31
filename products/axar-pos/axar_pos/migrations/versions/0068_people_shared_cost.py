"""Shared monthly operating cost and explicit allocation weights."""
import sqlalchemy as sa
from alembic import op
revision="0068"
down_revision="0067"
branch_labels=None
depends_on=None

def upgrade():
    op.create_table("people_shared_cost_revisions",
        sa.Column("id",sa.String(36),primary_key=True),sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),nullable=False),
        sa.Column("pool_key",sa.String(64),nullable=False),sa.Column("name",sa.String(100),nullable=False),
        sa.Column("period_start",sa.Date(),nullable=False),sa.Column("category",sa.String(10),nullable=False),
        sa.Column("revision",sa.Integer(),nullable=False),sa.Column("accrual_cents",sa.BigInteger(),nullable=False),
        sa.Column("payment_due_cents",sa.BigInteger()),sa.Column("status",sa.String(10),nullable=False),
        sa.Column("source_ref",sa.String(150)),sa.Column("note",sa.String(300),nullable=False),
        sa.Column("request_key",sa.String(64),nullable=False),sa.Column("request_hash",sa.String(64),nullable=False),
        sa.Column("created_by",sa.String(64),nullable=False),sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint("tenant_id","id",name="uq_people_shared_cost_id"),
        sa.UniqueConstraint("tenant_id","pool_key","period_start","revision",name="uq_people_shared_cost_revision"),
        sa.UniqueConstraint("tenant_id","request_key",name="uq_people_shared_cost_request"),
        sa.UniqueConstraint("tenant_id","source_ref",name="uq_people_shared_cost_source"),
        sa.CheckConstraint("revision >= 1 AND category IN ('rent','other') AND status IN ('estimated','confirmed')",name="ck_people_shared_cost_state"))
    op.create_table("people_shared_cost_weights",
        sa.Column("id",sa.String(36),primary_key=True),sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),nullable=False),
        sa.Column("revision_id",sa.String(36),nullable=False),sa.Column("location_id",sa.Integer(),nullable=False),
        sa.Column("weight_bp",sa.Integer(),nullable=False),
        sa.ForeignKeyConstraint(["tenant_id","revision_id"],["people_shared_cost_revisions.tenant_id","people_shared_cost_revisions.id"]),
        sa.ForeignKeyConstraint(["tenant_id","location_id"],["locations.tenant_id","locations.id"]),
        sa.UniqueConstraint("tenant_id","revision_id","location_id",name="uq_people_shared_cost_weight"),
        sa.CheckConstraint("weight_bp > 0 AND weight_bp <= 10000",name="ck_people_shared_weight"))
    for t in ("people_shared_cost_revisions","people_shared_cost_weights"):
        op.create_index(f"ix_{t}_tenant_id",t,["tenant_id"])
        if op.get_bind().dialect.name=="postgresql":
            policy="tenant_id = current_setting('app.tenant_id', true)"
            op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
            op.execute(f"CREATE POLICY tenant_isolation ON {t} USING ({policy}) WITH CHECK ({policy})")
            op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN GRANT SELECT, INSERT ON {t} TO axar_app; END IF; END $$")

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM people_shared_cost_revisions")):
        raise RuntimeError("Shared cost evidence exists; retain database and approved backup")
    op.drop_table("people_shared_cost_weights")
    op.drop_table("people_shared_cost_revisions")
