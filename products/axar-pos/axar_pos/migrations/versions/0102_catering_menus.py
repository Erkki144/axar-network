"""Named, versioned catering menu templates (CAT-2). Append-only: a changed menu is a new revision."""
import sqlalchemy as sa
from alembic import op

revision = "0102"
down_revision = "0101"
branch_labels = None
depends_on = None

T = "catering_menu_revisions"


def upgrade() -> None:
    op.create_table(
        T, sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("menu_id", sa.String(36), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("location_id", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("lines_json", sa.Text(), nullable=False),
        sa.Column("request_key", sa.String(64), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "location_id"], ["locations.tenant_id", "locations.id"]),
        sa.UniqueConstraint("tenant_id", "menu_id", "revision", name="uq_catering_menu_revision"),
        sa.UniqueConstraint("tenant_id", "request_key", name="uq_catering_menu_request"),
        sa.CheckConstraint("revision >= 1", name="ck_catering_menu_revision"))
    op.create_index(f"ix_{T}_tenant_id", T, ["tenant_id"])
    if op.get_bind().dialect.name == "postgresql":
        p = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute(f"ALTER TABLE {T} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {T} USING ({p}) WITH CHECK ({p})")
        op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') "
                   f"THEN GRANT SELECT, INSERT ON {T} TO axar_app; END IF; END $$")


def downgrade() -> None:
    if op.get_bind().scalar(sa.text(f"SELECT count(*) FROM {T}")):
        raise RuntimeError("Catering menus exist; retain database and approved backup")
    op.drop_table(T)
