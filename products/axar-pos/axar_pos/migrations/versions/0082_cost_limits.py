"""cost_limits: how much of the price the ingredients may cost (all, a group, a product)

Additive; advice only. The app never deletes a row: a limit taken back is NULL. Downgrade drops the table: the limits
are typed again in a minute and nothing else stands on them.
"""

import sqlalchemy as sa
from alembic import op

revision = "0082"
down_revision = "0081"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "cost_limits",
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), primary_key=True),
        sa.Column("scope", sa.String(40), primary_key=True),
        sa.Column("limit_bp", sa.Integer(), nullable=True),
        sa.Column("updated_by", sa.String(64), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("limit_bp IS NULL OR limit_bp > 0", name="ck_cost_limit_positive"),
    )
    if op.get_bind().dialect.name == "postgresql":
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute("ALTER TABLE cost_limits ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON cost_limits USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT ON cost_limits TO axar_app;
              GRANT UPDATE (limit_bp, updated_by, updated_at) ON cost_limits TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    op.drop_table("cost_limits")
