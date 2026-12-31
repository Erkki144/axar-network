"""Combos: several products sold together at one approved price (owner 30.12)."""
import sqlalchemy as sa
from alembic import op

revision = "0113"
down_revision = "0112"
branch_labels = None
depends_on = None

COLUMNS = tuple((table, column, kind) for table in ("order_lines", "sale_lines") for column, kind in (
    ("combo_no", sa.Integer), ("combo_version_id", lambda: sa.String(36)), ("combo_name", lambda: sa.String(60)),
    ("combo_off_cents", sa.BigInteger))) + (("kitchen_ticket_lines", "combo_name", lambda: sa.String(60)),)


def upgrade() -> None:
    op.create_table(
        "combos", sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("location_id", sa.Integer(), sa.ForeignKey("locations.id"), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")))
    op.create_table(
        "combo_versions", sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("combo_id", sa.Integer(), sa.ForeignKey("combos.id"), nullable=False),
        sa.Column("name", sa.String(60), nullable=False),
        sa.Column("price_cents", sa.BigInteger(), nullable=False),
        sa.Column("parts", sa.Text(), nullable=False),
        sa.Column("days", sa.Integer(), nullable=False),
        sa.Column("turn", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_by", sa.String(64), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("combo_id", "turn", name="uq_combo_version_turn"),
        sa.CheckConstraint("price_cents > 0", name="ck_combo_version_price"),
        sa.CheckConstraint("days BETWEEN 1 AND 127", name="ck_combo_version_days"))
    op.create_index("ix_combos_tenant_id", "combos", ["tenant_id"])
    for col in ("tenant_id", "combo_id"):
        op.create_index(f"ix_combo_versions_{col}", "combo_versions", [col])
    if op.get_bind().dialect.name == "postgresql":
        p = "tenant_id = current_setting('app.tenant_id', true)"
        for t in ("combos", "combo_versions"):
            op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
            op.execute(f"CREATE POLICY tenant_isolation ON {t} USING ({p}) WITH CHECK ({p})")
            seq = "GRANT USAGE, SELECT ON SEQUENCE combos_id_seq TO axar_app; " if t == "combos" else ""
            op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') "
                       f"THEN GRANT SELECT, INSERT, UPDATE ON {t} TO axar_app; {seq}END IF; END $$")
    for table, column, kind in COLUMNS:
        op.add_column(table, sa.Column(column, kind(), nullable=True))


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM sale_lines WHERE combo_version_id IS NOT NULL")):
        raise RuntimeError("Sales of combos exist; retain database and approved backup")
    for table, column, _kind in reversed(COLUMNS):
        op.drop_column(table, column)
    op.drop_table("combo_versions")
    op.drop_table("combos")
