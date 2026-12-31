"""How a dish is made and what it looks like (owner 30.12): one card per dish, with pictures."""
import sqlalchemy as sa
from alembic import op

revision = "0108"
down_revision = "0107"
branch_labels = None
depends_on = None

CARDS, PICTURES = "dish_cards", "dish_pictures"


def upgrade() -> None:
    op.create_table(
        CARDS, sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=True),
        sa.Column("output_item_id", sa.Integer(), sa.ForeignKey("items.id"), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("minutes", sa.Integer(), nullable=True),
        sa.Column("steps", sa.Text(), nullable=False),
        sa.Column("updated_by", sa.String(64), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "id", name="uq_dish_card_scope"),
        sa.UniqueConstraint("tenant_id", "product_id", name="uq_dish_card_product"),
        sa.UniqueConstraint("tenant_id", "output_item_id", name="uq_dish_card_item"),
        sa.CheckConstraint("(product_id IS NULL) <> (output_item_id IS NULL)", name="ck_dish_card_one_dish"))
    op.create_index(f"ix_{CARDS}_tenant_id", CARDS, ["tenant_id"])
    op.create_table(
        PICTURES, sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("card_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("thumb", sa.LargeBinary(), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "card_id"], [f"{CARDS}.tenant_id", f"{CARDS}.id"], name="fk_dish_picture_card"),
        sa.UniqueConstraint("tenant_id", "card_id", "sha256", name="uq_dish_picture_once"),
        sa.CheckConstraint("length(content) BETWEEN 1 AND 1500000 AND length(thumb) BETWEEN 1 AND 100000", name="ck_dish_picture_size"))
    op.create_index(f"ix_{PICTURES}_tenant_id", PICTURES, ["tenant_id"])
    if op.get_bind().dialect.name == "postgresql":
        p = "tenant_id = current_setting('app.tenant_id', true)"
        for t in (CARDS, PICTURES):
            op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
            op.execute(f"CREATE POLICY tenant_isolation ON {t} USING ({p}) WITH CHECK ({p})")
        op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') "
                   f"THEN GRANT SELECT, INSERT, UPDATE ON {CARDS} TO axar_app; "
                   f"GRANT USAGE, SELECT ON SEQUENCE {CARDS}_id_seq TO axar_app; "
                   f"GRANT SELECT, INSERT, DELETE ON {PICTURES} TO axar_app; "
                   f"GRANT UPDATE (position) ON {PICTURES} TO axar_app; END IF; END $$")


def downgrade() -> None:
    if op.get_bind().scalar(sa.text(f"SELECT count(*) FROM {CARDS}")):
        raise RuntimeError("Dish cards exist; retain database and approved backup")
    op.drop_table(PICTURES)
    op.drop_table(CARDS)
