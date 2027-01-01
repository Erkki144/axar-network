"""Which products take a discount and how much, and the named discounts a till chooses from (owner 30.12)."""
import sqlalchemy as sa
from alembic import op

revision = "0111"
down_revision = "0110"
branch_labels = None
depends_on = None

COLUMNS = (("products", "discount_max_pct", sa.Integer), ("product_groups", "discount_max_pct", sa.Integer),
           ("order_lines", "discount_name", lambda: sa.String(40)), ("sale_lines", "discount_name", lambda: sa.String(40)))


def upgrade() -> None:
    op.create_table(
        "discounts", sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("name", sa.String(40), nullable=False),
        sa.Column("pct", sa.Integer(), nullable=False),
        sa.Column("up_to", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("reason_code", sa.String(20), nullable=False),
        sa.Column("needs_manager", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("locations.id"), nullable=True),
        sa.Column("everything", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.CheckConstraint("pct BETWEEN 1 AND 100", name="ck_discount_pct"))
    op.create_index("ix_discounts_tenant_id", "discounts", ["tenant_id"])
    op.create_table(
        "discount_scopes", sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("discount_id", sa.Integer(), sa.ForeignKey("discounts.id"), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=True),
        sa.Column("group_id", sa.Integer(), sa.ForeignKey("product_groups.id"), nullable=True),
        sa.UniqueConstraint("discount_id", "product_id", name="uq_discount_scope_product"),
        sa.UniqueConstraint("discount_id", "group_id", name="uq_discount_scope_group"),
        sa.CheckConstraint("(product_id IS NULL) <> (group_id IS NULL)", name="ck_discount_scope_one"))
    for col in ("tenant_id", "discount_id"):
        op.create_index(f"ix_discount_scopes_{col}", "discount_scopes", [col])
    if op.get_bind().dialect.name == "postgresql":
        p = "tenant_id = current_setting('app.tenant_id', true)"
        for t, verbs in (("discounts", "SELECT, INSERT, UPDATE"), ("discount_scopes", "SELECT, INSERT, DELETE")):
            op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
            op.execute(f"CREATE POLICY tenant_isolation ON {t} USING ({p}) WITH CHECK ({p})")
            op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') "
                       f"THEN GRANT {verbs} ON {t} TO axar_app; "
                       f"GRANT USAGE, SELECT ON SEQUENCE {t}_id_seq TO axar_app; END IF; END $$")
    for table, column, kind in COLUMNS:
        op.add_column(table, sa.Column(column, kind(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.scalar(sa.text("SELECT count(*) FROM sale_lines WHERE discount_name IS NOT NULL")):
        raise RuntimeError("Sales with a named discount exist; retain database and approved backup")
    for table, column, _kind in reversed(COLUMNS):
        op.drop_column(table, column)
    op.drop_table("discount_scopes")
    op.drop_table("discounts")
