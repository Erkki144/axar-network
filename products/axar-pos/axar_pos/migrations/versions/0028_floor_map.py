"""floor map ("saalikaart", owner 09.12)

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-09

* dining_tables.seats: how many guests the table takes (office, shown on the map).
* dining_tables.map_row / map_col: the table's cell on the place's floor map (1-based,
  NULL = not placed: the till lists it after the placed ones).
* uq_table_map_cell: one ACTIVE table per square of a place's map, enforced by the database
  (partial unique index; a switched-off or unplaced table holds no square).
dining_tables already has full DML for axar_app (TENANT_TABLES): no new grants.
"""

import sqlalchemy as sa
from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None

CELL_WHERE = "active AND map_row IS NOT NULL AND map_col IS NOT NULL"


def upgrade() -> None:
    with op.batch_alter_table("dining_tables") as b:
        b.add_column(sa.Column("seats", sa.Integer(), nullable=True))
        b.add_column(sa.Column("map_row", sa.Integer(), nullable=True))
        b.add_column(sa.Column("map_col", sa.Integer(), nullable=True))
    op.create_index("uq_table_map_cell", "dining_tables", ["tenant_id", "location_id", "map_row", "map_col"],
                    unique=True, postgresql_where=sa.text(CELL_WHERE), sqlite_where=sa.text(CELL_WHERE))


def downgrade() -> None:
    op.drop_index("uq_table_map_cell", table_name="dining_tables")
    with op.batch_alter_table("dining_tables") as b:
        b.drop_column("map_col")
        b.drop_column("map_row")
        b.drop_column("seats")
