"""day closures: Z report per place and business day

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-07

One row per place and business day, numbered Z1, Z2, ... per place. The
figures are frozen as canonical JSON plus its SHA-256 (reconciliation R15
recomputes it). Append-only: the PostgreSQL app role gets SELECT/INSERT only.
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "day_closures",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("locations.id"), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("z_no", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("report_json", sa.Text(), nullable=False),
        sa.Column("report_hash", sa.String(64), nullable=False),
        sa.UniqueConstraint("tenant_id", "location_id", "business_date", name="uq_day_closure_day"),
        sa.UniqueConstraint("tenant_id", "location_id", "z_no", name="uq_day_closure_no"),
    )
    op.create_index("ix_day_closures_tenant_id", "day_closures", ["tenant_id"])
    op.create_index("ix_day_closures_location_id", "day_closures", ["location_id"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE day_closures ENABLE ROW LEVEL SECURITY")
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute(f"CREATE POLICY tenant_isolation ON day_closures USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT ON day_closures TO axar_app;
              GRANT USAGE, SELECT ON SEQUENCE day_closures_id_seq TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    op.drop_index("ix_day_closures_location_id", table_name="day_closures")
    op.drop_index("ix_day_closures_tenant_id", table_name="day_closures")
    op.drop_table("day_closures")
