"""Paid extras: which products they are offered with, the extras of a bill line, and whose extra a sale line is.

Additive; older bills and receipts have none. The kitchen note grows because it names the extras too."""
import sqlalchemy as sa
from alembic import op

revision = "0072"
down_revision = "0071"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "product_extras",
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), primary_key=True),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), primary_key=True),
        sa.Column("extra_id", sa.Integer(), sa.ForeignKey("products.id"), primary_key=True),
        sa.Column("sort", sa.Integer(), nullable=False),
    )
    op.add_column("order_lines", sa.Column("extras", sa.Text(), nullable=True))
    op.add_column("sale_lines", sa.Column("extra_of", sa.Integer(), nullable=True))
    if op.get_bind().dialect.name == "postgresql":
        op.alter_column("kitchen_ticket_lines", "note", type_=sa.String(600), existing_type=sa.String(140))
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute("ALTER TABLE product_extras ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON product_extras USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT, DELETE ON product_extras TO axar_app;
            END IF;
          END $$""")


def downgrade():
    # Whose extra a receipt line is and what the cook was told are never thrown away: restore the backup instead.
    for what, where in (("receipt lines of extras", "sale_lines WHERE extra_of IS NOT NULL"),
                        ("bill lines with extras", "order_lines WHERE extras IS NOT NULL"),
                        ("offered extras", "product_extras"),
                        ("long kitchen notes", "kitchen_ticket_lines WHERE length(note) > 140")):
        if op.get_bind().scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {where})")):
            raise RuntimeError(f"0072 downgrade refused: there are {what}; restore the backup instead")
    if op.get_bind().dialect.name == "postgresql":
        op.alter_column("kitchen_ticket_lines", "note", type_=sa.String(140), existing_type=sa.String(600))
    op.drop_column("sale_lines", "extra_of")
    op.drop_column("order_lines", "extras")
    op.drop_table("product_extras")
