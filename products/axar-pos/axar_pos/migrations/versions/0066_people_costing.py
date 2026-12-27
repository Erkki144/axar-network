"""PEOPLE management pay terms, work revisions and dated expense evidence.

Additive, no salary data inferred for existing POS staff. Employee identity
remains staff. Tenant-paired references prevent cross-company associations.
"""
import sqlalchemy as sa
from alembic import op

revision = "0066"
down_revision = "0054"
branch_labels = None
depends_on = None

TABLES = ("people_pay_terms", "people_work_revisions", "people_day_cost_revisions", "people_recurring_costs", "people_result_closes")


def _identity():
    return (
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
    )


def _trace():
    return (
        sa.Column("request_key", sa.String(64), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def upgrade():
    op.create_index("uq_staff_tenant_id", "staff", ["tenant_id", "id"], unique=True)
    op.create_index("uq_location_tenant_id", "locations", ["tenant_id", "id"], unique=True)
    op.create_table("people_pay_terms", *_identity(),
        sa.Column("staff_id", sa.String(36), nullable=False),
        sa.Column("location_id", sa.Integer(), nullable=True),
        sa.Column("position", sa.String(100), nullable=False),
        sa.Column("scope_key", sa.String(180), nullable=False),
        sa.Column("effective_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("gross_cents", sa.BigInteger(), nullable=False),
        sa.Column("employer_cost_bp", sa.Integer(), nullable=True),
        sa.Column("monthly_paid_minutes", sa.Integer(), nullable=True),
        *_trace(),
        sa.ForeignKeyConstraint(["tenant_id", "staff_id"], ["staff.tenant_id", "staff.id"]),
        sa.ForeignKeyConstraint(["tenant_id", "location_id"], ["locations.tenant_id", "locations.id"]),
        sa.UniqueConstraint("tenant_id", "staff_id", "scope_key", "effective_at", name="uq_people_term_effective"),
        sa.UniqueConstraint("tenant_id", "staff_id", "id", name="uq_people_term_staff_id"),
        sa.UniqueConstraint("tenant_id", "request_key", name="uq_people_term_request"),
        sa.CheckConstraint("gross_cents >= 0 AND (employer_cost_bp IS NULL OR employer_cost_bp >= 10000)",
                           name="ck_people_term_amount"),
        sa.CheckConstraint("(kind = 'monthly' AND location_id IS NULL AND scope_key = '*' AND monthly_paid_minutes IS NOT NULL AND monthly_paid_minutes > 0) OR "
                           "(kind = 'hourly' AND monthly_paid_minutes IS NULL)", name="ck_people_term_kind"))
    op.create_table("people_work_revisions", *_identity(),
        sa.Column("staff_id", sa.String(36), nullable=False),
        sa.Column("location_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.String(100), nullable=False),
        sa.Column("series_id", sa.String(36), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("unpaid_breaks_json", sa.Text(), nullable=False),
        sa.Column("correction_note", sa.String(300), nullable=False),
        sa.Column("pay_term_id", sa.String(36), nullable=True),
        *_trace(),
        sa.ForeignKeyConstraint(["tenant_id", "staff_id"], ["staff.tenant_id", "staff.id"]),
        sa.ForeignKeyConstraint(["tenant_id", "location_id"], ["locations.tenant_id", "locations.id"]),
        sa.ForeignKeyConstraint(["tenant_id", "staff_id", "pay_term_id"],
                                ["people_pay_terms.tenant_id", "people_pay_terms.staff_id", "people_pay_terms.id"]),
        sa.UniqueConstraint("tenant_id", "series_id", "revision", name="uq_people_work_revision"),
        sa.UniqueConstraint("tenant_id", "request_key", name="uq_people_work_request"),
        sa.CheckConstraint("revision >= 1 AND kind IN ('plan','attendance') AND status IN ('draft','approved','cancelled')",
                           name="ck_people_work_state"),
        sa.CheckConstraint("ends_at IS NULL OR ends_at > starts_at", name="ck_people_work_duration"),
        sa.CheckConstraint("(kind <> 'plan' AND status <> 'approved') OR ends_at IS NOT NULL",
                           name="ck_people_work_closed"))
    op.create_index("ix_people_work_staff", "people_work_revisions",
                    ["tenant_id", "staff_id", "kind", "starts_at"])
    op.create_table("people_day_cost_revisions", *_identity(),
        sa.Column("location_id", sa.Integer(), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("category", sa.String(10), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("amount_cents", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("note", sa.String(300), nullable=False),
        *_trace(),
        sa.ForeignKeyConstraint(["tenant_id", "location_id"], ["locations.tenant_id", "locations.id"]),
        sa.UniqueConstraint("tenant_id", "location_id", "business_date", "category", "revision",
                            name="uq_people_day_cost_revision"),
        sa.UniqueConstraint("tenant_id", "request_key", name="uq_people_day_cost_request"),
        sa.CheckConstraint("revision >= 1 AND category IN ('rent','other') AND status IN ('estimated','confirmed')",
                           name="ck_people_day_cost_state"))
    op.create_table("people_recurring_costs", *_identity(),
        sa.Column("location_id", sa.Integer(), nullable=False), sa.Column("category", sa.String(10), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False), sa.Column("monthly_cents", sa.BigInteger(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False), sa.Column("note", sa.String(300), nullable=False),
        *_trace(),
        sa.ForeignKeyConstraint(["tenant_id", "location_id"], ["locations.tenant_id", "locations.id"]),
        sa.UniqueConstraint("tenant_id", "location_id", "category", "effective_from", name="uq_people_recurring_effective"),
        sa.UniqueConstraint("tenant_id", "request_key", name="uq_people_recurring_request"),
        sa.CheckConstraint("monthly_cents >= 0 AND category IN ('rent','other')", name="ck_people_recurring_amount"))
    op.create_table("people_result_closes", *_identity(),
        sa.Column("location_id", sa.Integer(), nullable=False), sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False), sa.Column("snapshot_json", sa.Text(), nullable=False),
        sa.Column("snapshot_hash", sa.String(64), nullable=False), sa.Column("status", sa.String(12), nullable=False),
        sa.Column("reason", sa.String(300), nullable=False), *_trace(),
        sa.ForeignKeyConstraint(["tenant_id", "location_id"], ["locations.tenant_id", "locations.id"]),
        sa.UniqueConstraint("tenant_id", "location_id", "business_date", "revision", name="uq_people_result_close"),
        sa.UniqueConstraint("tenant_id", "request_key", name="uq_people_close_request"),
        sa.CheckConstraint("revision >= 1 AND status IN ('provisional','confirmed')", name="ck_people_close_state"))
    for table in TABLES:
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])
        if op.get_bind().dialect.name == "postgresql":
            policy = "tenant_id = current_setting('app.tenant_id', true)"
            op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({policy}) WITH CHECK ({policy})")
            op.execute(f"""DO $$ BEGIN
                  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
                    GRANT SELECT, INSERT ON {table} TO axar_app;
                  END IF; END $$""")


def downgrade():
    # Refuse to drop compensation/attendance evidence once recorded.
    conn = op.get_bind()
    if any(conn.scalar(sa.text(f"SELECT count(*) FROM {table}")) for table in TABLES):
        raise RuntimeError("PEOPLE evidence exists; retain database and restore an approved backup instead")
    for table in reversed(TABLES):
        op.drop_table(table)
    op.drop_index("uq_location_tenant_id", table_name="locations")
    op.drop_index("uq_staff_tenant_id", table_name="staff")
