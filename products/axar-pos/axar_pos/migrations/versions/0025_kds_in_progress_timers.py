"""kitchen screen: "töös" state per line and office-set timer thresholds (owner 08.12)

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-08

* kitchen_ticket_lines.started_at: a kitchen started its part ("Alusta"); nullable, old
  lines stay "new". The app may set it (column grant), nothing else on the line.
* locations.kds_warn_min / kds_late_min: when a ticket turns yellow / red on the kitchen
  screens of that place. Defaults 8 / 15 minutes (the values the screen used before).
"""

import sqlalchemy as sa
from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("kitchen_ticket_lines") as b:
        b.add_column(sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
    with op.batch_alter_table("locations") as b:
        b.add_column(sa.Column("kds_warn_min", sa.Integer(), nullable=False, server_default="8"))
        b.add_column(sa.Column("kds_late_min", sa.Integer(), nullable=False, server_default="15"))
    if op.get_bind().dialect.name == "postgresql":
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT UPDATE (started_at) ON kitchen_ticket_lines TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    with op.batch_alter_table("locations") as b:
        b.drop_column("kds_late_min")
        b.drop_column("kds_warn_min")
    with op.batch_alter_table("kitchen_ticket_lines") as b:
        b.drop_column("started_at")
