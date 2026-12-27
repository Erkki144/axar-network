"""item_groups: a tree that classifies stock items (PRODUCT CORE G1)

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-18

Sales products already have a group tree (``product_groups``); stock items (raw materials,
semi-finished, resale goods, packaging) had only ``kind``. A kitchen with hundreds of raw
materials needs "Kuivained > Jahu", "Piimatooted > Koor" to find, count and report them.

- ``item_groups``: tenant tree. A name is required, a group is never its own parent (CHECK);
  sibling names, cycles and depth are checked by the app. No DELETE grant: a group is archived
  (``active`` false), and only when nothing active is left in it - an item is never deleted or
  hidden by a group change.
- ``items.group_id``: the one group an item sits in (NULL = not grouped yet). Moving an item to
  another group is master data only: no stock movement, no value change, SKU unchanged.
- Substitutability (which raw material may replace which in a recipe) is NOT a group property:
  it needs its own owner-approved rules (PRODUCT_CORE.md [OTSUS]).
"""

import sqlalchemy as sa
from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "item_groups",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("parent_id", sa.Integer(), sa.ForeignKey("item_groups.id"), nullable=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("sort", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("changed_by", sa.String(64), nullable=True),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("length(trim(name)) > 0", name="ck_item_group_name"),
        sa.CheckConstraint("parent_id IS NULL OR parent_id <> id", name="ck_item_group_not_own_parent"),
    )
    op.create_index("ix_item_groups_tenant_id", "item_groups", ["tenant_id"])
    with op.batch_alter_table("items") as b:
        b.add_column(sa.Column("group_id", sa.Integer(), nullable=True))
        b.create_foreign_key("fk_items_group", "item_groups", ["group_id"], ["id"])
    op.create_index("ix_items_group_id", "items", ["group_id"])
    if op.get_bind().dialect.name == "postgresql":
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute("ALTER TABLE item_groups ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON item_groups USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              REVOKE ALL ON item_groups FROM axar_app;
              GRANT SELECT, INSERT ON item_groups TO axar_app;
              GRANT UPDATE (parent_id, name, sort, active, changed_by, changed_at) ON item_groups TO axar_app;
              GRANT USAGE, SELECT ON SEQUENCE item_groups_id_seq TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    op.drop_index("ix_items_group_id", table_name="items")
    with op.batch_alter_table("items") as b:
        b.drop_constraint("fk_items_group", type_="foreignkey")
        b.drop_column("group_id")
    op.drop_index("ix_item_groups_tenant_id", table_name="item_groups")
    op.drop_table("item_groups")
