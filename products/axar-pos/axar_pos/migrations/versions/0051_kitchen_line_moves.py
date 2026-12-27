"""kitchen_line_moves: units the kitchen has, now held by another bill (F66, 24.12)

Additive and append-only: ticket lines themselves never change. Bills merged or split before
the upgrade have no rows; their tickets stay at the table they were sent from.
"""

import sqlalchemy as sa
from alembic import op

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None

INDEXED = ("tenant_id", "ticket_line_id", "to_order_id")


def upgrade() -> None:
    op.create_table(
        "kitchen_line_moves",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("ticket_line_id", sa.Integer(), sa.ForeignKey("kitchen_ticket_lines.id"), nullable=False),
        sa.Column("from_order_id", sa.String(36), sa.ForeignKey("orders.id"), nullable=False),
        sa.Column("to_order_id", sa.String(36), sa.ForeignKey("orders.id"), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("quantity > 0", name="ck_kitchen_line_move_quantity"),
    )
    for col in INDEXED:
        op.create_index(f"ix_kitchen_line_moves_{col}", "kitchen_line_moves", [col])
    op.execute("ALTER TABLE kitchen_line_moves ENABLE ROW LEVEL SECURITY")
    policy = "tenant_id = current_setting('app.tenant_id', true)"
    op.execute(f"CREATE POLICY tenant_isolation ON kitchen_line_moves USING ({policy}) WITH CHECK ({policy})")
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
          GRANT SELECT, INSERT ON kitchen_line_moves TO axar_app;
          GRANT USAGE, SELECT ON SEQUENCE kitchen_line_moves_id_seq TO axar_app;
        END IF;
      END $$""")


def downgrade() -> None:
    op.drop_table("kitchen_line_moves")
