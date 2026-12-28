"""Authenticated, immutable raw time observations (PUNCH-R4). No approval/payroll."""
import sqlalchemy as sa
from alembic import op

revision = "0089"
down_revision = "0086"  # integrate with 0088/0091 explicitly
branch_labels = None
depends_on = None

TABLE = "people_punch_observations"


def upgrade():
    op.create_index("uq_devices_tenant_location_id", "devices", ["tenant_id", "location_id", "id"], unique=True)
    op.create_table(TABLE,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("staff_id", sa.String(36), nullable=False),
        sa.Column("location_id", sa.Integer(), nullable=False),
        sa.Column("device_id", sa.String(36), nullable=False),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("sequence", sa.BigInteger(), nullable=False),
        sa.Column("request_key", sa.String(64), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.String(10), nullable=False),
        sa.Column("reason", sa.String(300), nullable=False),
        sa.Column("position_id", sa.String(36)),
        sa.Column("position_name", sa.String(100)),
        sa.Column("plan_revision_id", sa.String(36)),
        sa.Column("pay_term_id", sa.String(36)),
        sa.ForeignKeyConstraint(["tenant_id", "staff_id"], ["staff.tenant_id", "staff.id"]),
        sa.ForeignKeyConstraint(["tenant_id", "location_id"], ["locations.tenant_id", "locations.id"]),
        sa.ForeignKeyConstraint(["tenant_id", "location_id", "device_id"], ["devices.tenant_id", "devices.location_id", "devices.id"]),
        sa.ForeignKeyConstraint(["tenant_id", "position_id"], ["people_positions.tenant_id", "people_positions.id"]),
        sa.ForeignKeyConstraint(["tenant_id", "staff_id", "plan_revision_id"], ["people_work_revisions.tenant_id", "people_work_revisions.staff_id", "people_work_revisions.id"]),
        sa.ForeignKeyConstraint(["tenant_id", "staff_id", "pay_term_id"], ["people_pay_terms.tenant_id", "people_pay_terms.staff_id", "people_pay_terms.id"]),
        sa.UniqueConstraint("tenant_id", "request_key", name="uq_people_punch_request"),
        sa.UniqueConstraint("tenant_id", "staff_id", "sequence", name="uq_people_punch_sequence"),
        sa.UniqueConstraint("tenant_id","staff_id","id",name="uq_people_punch_staff_id"),
        sa.CheckConstraint("sequence > 0 AND kind IN ('start','break_start','break_end','end')", name="ck_people_punch_action"),
        sa.CheckConstraint("(state = 'accepted' AND reason = '') OR (state = 'held' AND reason <> '')", name="ck_people_punch_state"),
        sa.CheckConstraint("(position_id IS NULL) = (position_name IS NULL)", name="ck_people_punch_position"),
        sa.CheckConstraint("kind = 'start' OR (position_id IS NULL AND plan_revision_id IS NULL AND pay_term_id IS NULL)", name="ck_people_punch_context"),
    )
    op.create_index("ix_people_punch_observations_tenant_id", TABLE, ["tenant_id"])
    op.create_index("ix_people_punch_location_time", TABLE, ["tenant_id", "location_id", "recorded_at"])
    if op.get_bind().dialect.name == "postgresql":
        p = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {TABLE} USING ({p}) WITH CHECK ({p})")
        op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN GRANT SELECT, INSERT ON {TABLE} TO axar_app; END IF; END $$")


def downgrade():
    if op.get_bind().scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {TABLE})")):
        raise RuntimeError("Raw time observations exist; retain database and approved backup")
    op.drop_table(TABLE)
    op.drop_index("uq_devices_tenant_location_id", table_name="devices")
