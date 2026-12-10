"""explicit register grants (#81, AION 05.12)

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-05

Until now a staff member WITHOUT grant rows could work on every register at
their role locations (implicit "all"), including registers added later.
From now on access is explicit and fail-closed: no rows = no till.

Data step, so nobody loses or gains access silently: every ACTIVE staff
member who has no grant rows gets one row per register that is active today
at a location where they hold a role (a tenant-wide role covers every active
register of the tenant). That is exactly what they could use before this
migration. Registers created after it are NOT granted to anyone until the
office decides. Inactive registers are not granted (they could not sell
anyway). Rows are marked created_by = 'migration-0012' for the audit trail.

Downgrade removes only the rows this migration added; the schema is
unchanged in both directions.
"""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

MARK = "migration-0012"


def upgrade() -> None:
    op.execute(f"""
        INSERT INTO staff_register_grants (tenant_id, staff_id, register_id, created_by, created_at)
        SELECT DISTINCT s.tenant_id, s.id, r.id, '{MARK}', CURRENT_TIMESTAMP
        FROM staff s
        JOIN staff_roles sr ON sr.staff_id = s.id
        JOIN registers r ON r.tenant_id = s.tenant_id AND r.active
             AND (sr.location_id IS NULL OR r.location_id = sr.location_id)
        WHERE s.active
          AND NOT EXISTS (SELECT 1 FROM staff_register_grants g WHERE g.staff_id = s.id)
    """)


def downgrade() -> None:
    op.execute(f"DELETE FROM staff_register_grants WHERE created_by = '{MARK}'")
