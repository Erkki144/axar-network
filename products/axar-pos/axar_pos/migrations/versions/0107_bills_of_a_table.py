"""Several bills at one table (owner 29.12): a guest's items on a bill of their own. A table still has ONE
bill of its own (``part_of`` NULL) while anything is unpaid; the others point at it."""
import sqlalchemy as sa
from alembic import op

revision = "0107"
down_revision = "0106"
branch_labels = None
depends_on = None

LIVE = "status IN ('open', 'partially_paid')"


def _one_per_table(where: str) -> None:
    op.drop_index("uq_one_open_order_per_table", table_name="orders")
    op.create_index("uq_one_open_order_per_table", "orders", ["table_id"], unique=True,
                    sqlite_where=sa.text(where), postgresql_where=sa.text(where))


def upgrade() -> None:
    op.add_column("orders", sa.Column("part_of", sa.String(36), sa.ForeignKey("orders.id"), nullable=True))
    op.create_index("ix_orders_part_of", "orders", ["part_of"])
    _one_per_table(LIVE + " AND part_of IS NULL")


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM orders WHERE part_of IS NOT NULL")):
        raise RuntimeError("Bills split at one table exist; retain database and approved backup")
    _one_per_table(LIVE)
    op.drop_index("ix_orders_part_of", table_name="orders")
    op.drop_column("orders", "part_of")
