"""kitchen_ticket_lines.crossed_at: the cook has made this item, the rest of the ticket is still cooking (owner 30.12)."""
import sqlalchemy as sa
from alembic import op

revision = "0110"
down_revision = "0109"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("kitchen_ticket_lines", sa.Column("crossed_at", sa.DateTime(timezone=True), nullable=True))
    if op.get_bind().dialect.name == "postgresql":
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT UPDATE (crossed_at) ON kitchen_ticket_lines TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    op.drop_column("kitchen_ticket_lines", "crossed_at")
