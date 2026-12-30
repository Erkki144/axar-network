"""Time prices: an approved price of a product between two times of some days (owner 30.12)."""
import sqlalchemy as sa
from alembic import op

revision = "0114"
down_revision = "0113"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "time_prices", sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("locations.id"), nullable=True),
        sa.Column("price_cents", sa.BigInteger(), nullable=False),
        sa.Column("days", sa.Integer(), nullable=False),
        sa.Column("from_minute", sa.Integer(), nullable=False),
        sa.Column("to_minute", sa.Integer(), nullable=False),
        sa.Column("first_day", sa.Date(), nullable=True),
        sa.Column("last_day", sa.Date(), nullable=True),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("replaces_id", sa.String(36), nullable=True),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_by", sa.String(64), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_by", sa.String(64), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("price_cents > 0", name="ck_time_price_cents"),
        sa.CheckConstraint("days BETWEEN 1 AND 127", name="ck_time_price_days"),
        sa.CheckConstraint("from_minute BETWEEN 0 AND 1439 AND to_minute BETWEEN 0 AND 1440 AND from_minute <> to_minute",
                           name="ck_time_price_window"))
    for col in ("tenant_id", "product_id"):
        op.create_index(f"ix_time_prices_{col}", "time_prices", [col])
    if op.get_bind().dialect.name == "postgresql":
        p = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute("ALTER TABLE time_prices ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON time_prices USING ({p}) WITH CHECK ({p})")
        op.execute("DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') "
                   "THEN GRANT SELECT, INSERT, UPDATE ON time_prices TO axar_app; END IF; END $$")


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM time_prices WHERE status = 'approved'")):
        raise RuntimeError("Approved time prices exist and prove past sales; retain database and approved backup")
    op.drop_table("time_prices")
