"""Append-only SAFE corrective action, typed recheck and independent review."""
import sqlalchemy as sa
from alembic import op
revision="0099"
down_revision="0098"
branch_labels=None
depends_on=None

def upgrade():
    op.create_index("uq_safe_observation_scope","safe_observations",["tenant_id","id"],unique=True)
    t="safe_deviation_events"
    op.create_table(t,sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),nullable=False),
        sa.Column("observation_id",sa.String(36),nullable=False),
        sa.Column("sequence",sa.Integer(),nullable=False),
        sa.Column("kind",sa.String(16),nullable=False),
        sa.Column("outcome",sa.String(16),nullable=False),
        sa.Column("payload_enc",sa.Text(),nullable=False),
        sa.Column("payload_hash",sa.String(64),nullable=False),
        sa.Column("request_key",sa.String(64),nullable=False),
        sa.Column("request_hash",sa.String(64),nullable=False),
        sa.Column("created_by",sa.String(36),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.ForeignKeyConstraint(["tenant_id","observation_id"],["safe_observations.tenant_id","safe_observations.id"]),
        sa.ForeignKeyConstraint(["tenant_id","created_by"],["staff.tenant_id","staff.id"]),
        sa.UniqueConstraint("tenant_id","observation_id","sequence",name="uq_safe_deviation_sequence"),
        sa.UniqueConstraint("tenant_id","request_key",name="uq_safe_deviation_request"),
        sa.CheckConstraint("sequence >= 1 AND ((kind='action' AND outcome='recorded') OR (kind='recheck' AND outcome IN ('pass','deviation')) OR (kind='verify' AND outcome='verified'))",name="ck_safe_deviation_event"))
    op.create_index(f"ix_{t}_tenant_id",t,["tenant_id"])
    if op.get_bind().dialect.name=="postgresql":
        p="tenant_id = current_setting('app.tenant_id', true)"
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {t} USING ({p}) WITH CHECK ({p})")
        op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN GRANT SELECT, INSERT ON {t} TO axar_app; END IF; END $$")

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM safe_deviation_events")):
        raise RuntimeError("SAFE corrective evidence exists; retain database and approved backup")
    op.drop_table("safe_deviation_events")
    op.drop_index("uq_safe_observation_scope",table_name="safe_observations")
