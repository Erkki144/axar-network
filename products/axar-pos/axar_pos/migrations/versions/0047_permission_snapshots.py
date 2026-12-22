"""Signed staff permission snapshots per till (#81 O2b).

0046 is taken by a separate accounting candidate (see PR #236); whichever
merges second sets its down_revision to the other one.
"""

import sqlalchemy as sa
from alembic import op

revision = "0047"
down_revision = "0045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "permission_snapshots",
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("device_id", sa.String(64), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("signature", sa.String(100), nullable=True),
    )
    op.create_index("ix_permission_snapshots_device", "permission_snapshots", ["tenant_id", "device_id", "version"])
    op.add_column("device_inbox", sa.Column("entry_at", sa.DateTime(timezone=True), nullable=True))
    if op.get_bind().dialect.name == "postgresql":
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute("ALTER TABLE permission_snapshots ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON permission_snapshots USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT ON permission_snapshots TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    op.drop_column("device_inbox", "entry_at")
    op.drop_table("permission_snapshots")
