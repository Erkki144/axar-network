"""where a product is made (prep station); counter (express) kitchen tickets

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-07

Owner 07.12: "kööki infot ei saa saata". A real restaurant POS routes each item
to the place that makes it, and a counter (quick-service) sale is paid first and
then made.

* products.prep_station: kitchen | bar | NULL (handed over at the counter).
  Existing products keep today's behaviour (kitchen); the owner changes them in
  the office product card.
* kitchen_ticket_lines.station: where that line is made.
* kitchen_tickets.kind (table | counter), kitchen_tickets.sale_id (unique, the
  counter sale the ticket came from); order_id becomes nullable because a counter
  ticket has no open order. Additive; existing tickets stay table tickets.
"""

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("products", sa.Column("prep_station", sa.String(16), nullable=True, server_default="kitchen"))
    op.add_column("kitchen_ticket_lines", sa.Column("station", sa.String(16), nullable=True))
    op.add_column("kitchen_tickets", sa.Column("kind", sa.String(8), nullable=False, server_default="table"))
    op.add_column("kitchen_tickets", sa.Column("sale_id", sa.String(36), sa.ForeignKey("sales.id"), nullable=True))
    op.create_unique_constraint("uq_kitchen_tickets_sale_id", "kitchen_tickets", ["sale_id"])
    op.alter_column("kitchen_tickets", "order_id", existing_type=sa.String(36), nullable=True)


def downgrade() -> None:
    op.execute("DELETE FROM kitchen_ticket_lines WHERE ticket_id IN (SELECT id FROM kitchen_tickets WHERE order_id IS NULL)")
    op.execute("DELETE FROM kitchen_tickets WHERE order_id IS NULL")
    op.alter_column("kitchen_tickets", "order_id", existing_type=sa.String(36), nullable=False)
    op.drop_constraint("uq_kitchen_tickets_sale_id", "kitchen_tickets", type_="unique")
    op.drop_column("kitchen_tickets", "sale_id")
    op.drop_column("kitchen_tickets", "kind")
    op.drop_column("kitchen_ticket_lines", "station")
    op.drop_column("products", "prep_station")
