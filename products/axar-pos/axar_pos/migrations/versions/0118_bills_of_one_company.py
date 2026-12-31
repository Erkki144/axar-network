"""orders.visit_of: the bill of the table a guest's bill was split from. Unlike ``part_of`` it stays when that bill is
paid first, so the money and the guests of one company at a table can be put together afterwards."""
import sqlalchemy as sa
from alembic import op

revision = "0118"
down_revision = "0117"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("visit_of", sa.String(36), sa.ForeignKey("orders.id"), nullable=True))
    op.create_index("ix_orders_visit_of", "orders", ["visit_of"])
    op.create_index("ix_orders_merged_into", "orders", ["merged_into"])
    op.execute("UPDATE orders SET visit_of = part_of WHERE part_of IS NOT NULL")


def downgrade() -> None:
    op.drop_index("ix_orders_merged_into", table_name="orders")
    op.drop_index("ix_orders_visit_of", table_name="orders")
    op.drop_column("orders", "visit_of")
