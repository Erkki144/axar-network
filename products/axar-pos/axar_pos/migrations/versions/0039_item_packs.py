"""item_packs: purchase packs and supplier codes of a stock item (#60 product chain P1)

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-18

A delivery line was always in the item's base unit: "2 boxes x 12 bottles" had to be turned into
24 by hand, and the box barcode or the supplier's own code meant nothing to the system.

- ``item_packs``: one way an item is bought - a name ("Kast 12 tk"), how many base units it
  holds (``qty_micro``, fixed for ever: a different size is a new pack, so history never
  changes), optionally its barcode (unique in the company) and the supplier's code for it
  (unique per supplier). The app may rename or retire a pack (column grant), never resize it.
- ``supplier_document_lines.pack_id`` / ``pack_count``: the line as the supplier wrote it.
  The base quantity stays in ``qty_micro`` = pack_count x pack size, computed by the server.
  Old lines keep NULL: nothing is rewritten.
"""

import sqlalchemy as sa
from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "item_packs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("item_id", sa.Integer(), sa.ForeignKey("items.id"), nullable=False),
        sa.Column("name", sa.String(60), nullable=False),
        sa.Column("qty_micro", sa.BigInteger(), nullable=False),
        sa.Column("barcode", sa.String(32), nullable=True),
        sa.Column("supplier_id", sa.Integer(), sa.ForeignKey("suppliers.id"), nullable=True),
        sa.Column("supplier_sku", sa.String(64), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("qty_micro > 0", name="ck_item_pack_qty_positive"),
        sa.CheckConstraint("supplier_sku IS NULL OR supplier_id IS NOT NULL", name="ck_item_pack_sku_needs_supplier"),
        sa.UniqueConstraint("tenant_id", "barcode", name="uq_item_pack_barcode"),
        sa.UniqueConstraint("tenant_id", "supplier_id", "supplier_sku", name="uq_item_pack_supplier_sku"),
    )
    op.create_index("ix_item_packs_tenant_id", "item_packs", ["tenant_id"])
    op.create_index("ix_item_packs_item_id", "item_packs", ["item_id"])
    with op.batch_alter_table("supplier_document_lines") as b:
        b.add_column(sa.Column("pack_id", sa.Integer(), sa.ForeignKey("item_packs.id", name="fk_doc_line_pack"),
                               nullable=True))
        b.add_column(sa.Column("pack_count", sa.Integer(), nullable=True))
        b.create_check_constraint("ck_doc_line_pack_pair",
                                  "(pack_id IS NULL AND pack_count IS NULL) OR (pack_id IS NOT NULL AND pack_count IS NOT NULL AND pack_count > 0)")
    if op.get_bind().dialect.name == "postgresql":
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute("ALTER TABLE item_packs ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON item_packs USING ({policy}) WITH CHECK ({policy})")
        op.execute("""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
              GRANT SELECT, INSERT ON item_packs TO axar_app;
              GRANT UPDATE (name, active) ON item_packs TO axar_app;
              GRANT USAGE, SELECT ON SEQUENCE item_packs_id_seq TO axar_app;
            END IF;
          END $$""")


def downgrade() -> None:
    with op.batch_alter_table("supplier_document_lines") as b:
        b.drop_constraint("ck_doc_line_pack_pair", type_="check")
        b.drop_constraint("fk_doc_line_pack", type_="foreignkey")
        b.drop_column("pack_count")
        b.drop_column("pack_id")
    op.drop_index("ix_item_packs_item_id", table_name="item_packs")
    op.drop_index("ix_item_packs_tenant_id", table_name="item_packs")
    op.drop_table("item_packs")
