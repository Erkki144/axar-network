"""auth_events.detail: as long as what happened, not 300 characters (F147)

Rows were cut in the middle of their JSON. The column becomes text: on PostgreSQL no row is rewritten, and
rows that were cut already stay as they are. SQLite never held anybody to the length; there
``db.migrate`` only makes the column the same as in a new database. Going back refuses
while longer rows exist: a log is not shortened. Whichever draft merges later moves its down_revision.
"""

import sqlalchemy as sa
from alembic import op

revision = "0079"
down_revision = "0078"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.alter_column("auth_events", "detail", type_=sa.Text(), existing_type=sa.String(300), existing_nullable=True)


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.alter_column("auth_events", "detail", type_=sa.String(300), existing_type=sa.Text(), existing_nullable=True)
