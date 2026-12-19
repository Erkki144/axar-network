"""supplier_item_names: what a supplier calls our item, learned only when a person confirms it
(PRODUCT CORE slice 1)

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-18

Every supplier writes the same potato differently ("KARTUL PESTUD 25KG", "Kartul pestud 25 kg",
"kartlu 25kg"). Until now a receiving person had to find our item for every line of every
delivery, every time.

- ``supplier_item_names``: one supplier's spelling of one line (normalised in ``name_key``) and
  the item - and, when the name means a pack, the pack - a PERSON confirmed it to be. Unique per
  (supplier, name_key). Nothing is ever learned without that confirmation; a suggestion is never
  stored here. Re-pointing a name is an UPDATE of item/pack (column grant, audited by the app);
  documents keep their own item/pack, so history never changes. No DELETE grant.
- ``supplier_document_lines.supplier_name`` / ``supplier_code``: the line as the supplier
  wrote it, kept beside our item so a review can always show both. Old lines keep NULL.
"""

import sqlalchemy as sa
from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "supplier_item_names",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("supplier_id", sa.Integer(), sa.ForeignKey("suppliers.id"), nullable=False),
        sa.Column("name_key", sa.String(200), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("item_id", sa.Integer(), sa.ForeignKey("items.id"), nullable=False),
        sa.Column("pack_id", sa.Integer(), sa.ForeignKey("item_packs.id"), nullable=True),
        sa.Column("confirmed_by", sa.String(64), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("changed_by", sa.String(64), nullable=True),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("length(name_key) > 0", name="ck_supplier_name_key_nonempty"),
        sa.UniqueConstraint("tenant_id", "supplier_id", "name_key", name="uq_supplier_item_name"),
    )
    op.create_index("ix_supplier_item_names_tenant_id", "supplier_item_names", ["tenant_id"])
    with op.batch_alter_table("supplier_document_lines") as b:
        b.add_column(sa.Column("supplier_name", sa.String(200), nullable=True))
        b.add_column(sa.Column("supplier_code", sa.String(64), nullable=True))
    if op.get_bind().dialect.name == "postgresql":
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute("ALTER TABLE supplier_item_names ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON supplier_item_names USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT ON supplier_item_names TO axar_app;
              GRANT UPDATE (item_id, pack_id, changed_by, changed_at) ON supplier_item_names TO axar_app;
              GRANT USAGE, SELECT ON SEQUENCE supplier_item_names_id_seq TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    with op.batch_alter_table("supplier_document_lines") as b:
        b.drop_column("supplier_code")
        b.drop_column("supplier_name")
    op.drop_index("ix_supplier_item_names_tenant_id", table_name="supplier_item_names")
    op.drop_table("supplier_item_names")
