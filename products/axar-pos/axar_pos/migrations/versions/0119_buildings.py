"""Buildings (#32): several places of one company under one roof, so that the sales report can put them together.

``locations.building_id`` is empty for every existing place: nobody is put into a building by guesswork."""
import sqlalchemy as sa
from alembic import op

revision = "0119"
down_revision = "0118"
branch_labels = None
depends_on = None

T = "buildings"


def upgrade() -> None:
    op.create_table(
        T, sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("name_key", sa.String(240), nullable=False),
        sa.UniqueConstraint("tenant_id", "name_key", name="uq_building_name"))
    op.create_index("ix_buildings_tenant_id", T, ["tenant_id"])
    op.add_column("locations", sa.Column("building_id", sa.Integer(), sa.ForeignKey("buildings.id"), nullable=True))
    if op.get_bind().dialect.name == "postgresql":
        p = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute(f"ALTER TABLE {T} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {T} USING ({p}) WITH CHECK ({p})")
        op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') "
                   f"THEN GRANT SELECT, INSERT, UPDATE ON {T} TO axar_app; "
                   f"GRANT USAGE, SELECT ON SEQUENCE {T}_id_seq TO axar_app; END IF; END $$")


def downgrade() -> None:
    op.drop_column("locations", "building_id")
    op.drop_table(T)
