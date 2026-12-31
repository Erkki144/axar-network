"""The goods an event really took from the stock, and what came back (#415 W2). Append-only, as the movements they stand for."""
import sqlalchemy as sa
from alembic import op

revision = "0117"
down_revision = "0116"
branch_labels = None
depends_on = None

T = "catering_goods_entries"


def upgrade() -> None:
    op.create_table(
        T, sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("draft_id", sa.String(36), nullable=False),
        sa.Column("warehouse_id", sa.Integer(), nullable=False),
        sa.Column("returns_id", sa.String(36), nullable=True),
        sa.Column("value_cents", sa.BigInteger(), nullable=False),
        sa.Column("unpriced_items", sa.Text(), nullable=False),
        sa.Column("happened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("request_key", sa.String(64), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "draft_id"], ["catering_drafts.tenant_id", "catering_drafts.id"]),
        sa.ForeignKeyConstraint(["tenant_id", "warehouse_id"], ["warehouses.tenant_id", "warehouses.id"]),
        sa.ForeignKeyConstraint(["tenant_id", "draft_id", "warehouse_id", "returns_id"],
                                [f"{T}.tenant_id", f"{T}.draft_id", f"{T}.warehouse_id", f"{T}.id"]),
        sa.UniqueConstraint("tenant_id", "draft_id", "warehouse_id", "id", name="uq_catering_goods_entry"),
        sa.UniqueConstraint("tenant_id", "request_key", name="uq_catering_goods_request"),
        sa.CheckConstraint("(returns_id IS NULL AND value_cents >= 0) OR (returns_id IS NOT NULL AND value_cents <= 0)",
                           name="ck_catering_goods_value"))
    op.create_index(f"ix_{T}_tenant_id", T, ["tenant_id"])
    op.create_index(f"ix_{T}_event", T, ["tenant_id", "draft_id"])
    if op.get_bind().dialect.name == "postgresql":
        p = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute(f"ALTER TABLE {T} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {T} USING ({p}) WITH CHECK ({p})")
        op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') "
                   f"THEN GRANT SELECT, INSERT ON {T} TO axar_app; END IF; END $$")


def downgrade() -> None:
    if op.get_bind().scalar(sa.text(f"SELECT count(*) FROM {T}")):
        raise RuntimeError("Goods of events are taken; retain database and approved backup")
    op.drop_table(T)
