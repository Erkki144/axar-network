"""Paid extras (owner 29.12): which products are offered with which, and what a bill line was ordered with.

0104 is kept for the catering save intents of another branch."""
import sqlalchemy as sa
from alembic import op

revision = "0105"
down_revision = "0103"
branch_labels = None
depends_on = None

T = "product_extras"


def upgrade() -> None:
    op.create_table(
        T, sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("extra_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=True),
        sa.Column("group_id", sa.Integer(), sa.ForeignKey("product_groups.id"), nullable=True),
        sa.UniqueConstraint("tenant_id", "extra_id", "product_id", name="uq_product_extra_product"),
        sa.UniqueConstraint("tenant_id", "extra_id", "group_id", name="uq_product_extra_group"),
        sa.CheckConstraint("(product_id IS NULL) <> (group_id IS NULL)", name="ck_product_extra_one_place"))
    op.create_index(f"ix_{T}_tenant_id", T, ["tenant_id"])
    if op.get_bind().dialect.name == "postgresql":
        p = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute(f"ALTER TABLE {T} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {T} USING ({p}) WITH CHECK ({p})")
        op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') "
                   f"THEN GRANT SELECT, INSERT, DELETE ON {T} TO axar_app; "
                   f"GRANT USAGE, SELECT ON SEQUENCE {T}_id_seq TO axar_app; END IF; END $$")
    op.add_column("order_lines", sa.Column("extras", sa.Text(), nullable=True))
    op.add_column("kitchen_ticket_lines", sa.Column("extras", sa.Text(), nullable=True))
    op.add_column("sale_lines", sa.Column("extra_of", sa.Integer(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    for table, column in (("order_lines", "extras"), ("kitchen_ticket_lines", "extras"), ("sale_lines", "extra_of")):
        if bind.scalar(sa.text(f"SELECT count(*) FROM {table} WHERE {column} IS NOT NULL")):
            raise RuntimeError("Sales with extras exist; retain database and approved backup")
    op.drop_column("sale_lines", "extra_of")
    op.drop_column("kitchen_ticket_lines", "extras")
    op.drop_column("order_lines", "extras")
    op.drop_table(T)
