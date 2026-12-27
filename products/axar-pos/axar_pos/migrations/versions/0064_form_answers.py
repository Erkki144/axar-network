"""form_answers: one press in the office, one piece of work (F116)

Additive. The key goes in with the work itself; the answer beside it is kept two days (form_once.py deletes the
person's own older ones, hence DELETE). 0053, 0054, 0056-0061 and 0063 are held by open drafts: whichever merges
later moves its down_revision.
"""

import sqlalchemy as sa
from alembic import op

revision = "0064"
down_revision = "0062"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "form_answers",
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), primary_key=True),
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("staff_id", sa.String(64), nullable=False),
        sa.Column("asked", sa.String(64), nullable=False),
        sa.Column("status", sa.Integer(), nullable=True),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    if op.get_bind().dialect.name == "postgresql":
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute("ALTER TABLE form_answers ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON form_answers USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT, DELETE ON form_answers TO axar_app;
              GRANT UPDATE (status, answer) ON form_answers TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    op.drop_table("form_answers")
