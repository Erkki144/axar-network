"""price_versions.follows_base, devices.goods_at: a place goes back to the base price; when a till had it all

A price list could say a price or "not sold", never "the base price again": a place that once had its own price kept
it for good. ``follows_base`` says that. ``goods_at`` is when a till with its own database last confirmed that its
products and prices are the centre's. Additive. The downgrade refuses while a decision "base price again" exists:
without the column it would read "not sold".
"""

import sqlalchemy as sa
from alembic import op

revision = "0094"
down_revision = "0087"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("price_versions", sa.Column("follows_base", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("devices", sa.Column("goods_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    n = op.get_bind().execute(sa.text("SELECT count(*) FROM price_versions WHERE follows_base")).scalar()
    if n:
        raise RuntimeError(f"{n} prices say 'the base price again'; without this column they would read 'not sold'")
    op.drop_column("devices", "goods_at")
    op.drop_column("price_versions", "follows_base")
