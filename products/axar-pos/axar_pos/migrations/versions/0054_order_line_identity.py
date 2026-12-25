"""A bill may hold the same product on several lines (ROADMAP_ONE 1.4, 25.12)

"One burger without onion, one plain": each line keeps its own note, course and discount, and
``order_lines.id`` names it. Only the rule "one line per product" goes; no row changes.

0055 was merged first, so this one comes after it. 0053 is reserved for the legal receipt
profile (#294), which points its ``down_revision`` at the head it meets.

Downgrade refuses while a bill holds a product on two lines: it never joins or drops lines.
"""

from alembic import op

revision = "0054"
down_revision = "0055"
branch_labels = None
depends_on = None

NAME = "order_lines_order_id_product_id_key"


def upgrade() -> None:
    op.drop_constraint(NAME, "order_lines", type_="unique")


def downgrade() -> None:
    op.create_unique_constraint(NAME, "order_lines", ["order_id", "product_id"])
