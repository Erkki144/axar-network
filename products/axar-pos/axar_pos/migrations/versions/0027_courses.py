"""courses: hold and fire ("käigud: hoia / saada", owner 08.12)

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-08

* order_lines.course: 1–4, NULL = no course (goes to the kitchen at once, as before).
* orders.fired_course: the highest course already called; "Saada" sends lines without a
  course or with course <= fired_course, "Saada käik N" raises it to N.
* kitchen_ticket_lines.course: shown on the kitchen screen ("K2").
"""

import sqlalchemy as sa
from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("orders") as b:
        b.add_column(sa.Column("fired_course", sa.Integer(), nullable=False, server_default="1"))
    with op.batch_alter_table("order_lines") as b:
        b.add_column(sa.Column("course", sa.Integer(), nullable=True))
    with op.batch_alter_table("kitchen_ticket_lines") as b:
        b.add_column(sa.Column("course", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("kitchen_ticket_lines") as b:
        b.drop_column("course")
    with op.batch_alter_table("order_lines") as b:
        b.drop_column("course")
    with op.batch_alter_table("orders") as b:
        b.drop_column("fired_course")
