"""Append-only classification evidence and independent delivery status."""
import sqlalchemy as sa
from alembic import op

revision = "0059"
down_revision = "0058"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("sale_group_receipt_proofs",
        sa.Column("inbox_id", sa.Integer(), sa.ForeignKey("device_inbox.id"), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("wire", sa.Text(), nullable=False),
        sa.Column("local_receipt_no", sa.Integer(), nullable=False),
        sa.Column("summary_hash", sa.String(64), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_sale_group_receipt_proofs_tenant_id", "sale_group_receipt_proofs", ["tenant_id"])
    op.create_table("sale_group_proofs",
        sa.Column("sale_line_id", sa.Integer(), sa.ForeignKey("sale_lines.id"), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("inbox_id", sa.Integer(), sa.ForeignKey("sale_group_receipt_proofs.inbox_id"), nullable=False),
        sa.Column("path", sa.Text(), nullable=False))
    op.create_index("ix_sale_group_proofs_tenant_id", "sale_group_proofs", ["tenant_id"])
    op.add_column("sync_outbox", sa.Column("group_proof_status", sa.String(16), nullable=True))
    op.add_column("sync_outbox", sa.Column("group_proof_next_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_sync_outbox_group_proof", "sync_outbox",
                    ["tenant_id", "device_id", "group_proof_status", "entry_type", "seq"])
    if op.get_bind().dialect.name == "postgresql":
        for table in ("sale_group_receipt_proofs", "sale_group_proofs"):
            op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            policy = "tenant_id = current_setting('app.tenant_id', true)"
            op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({policy}) WITH CHECK ({policy})")
            op.execute(f"""DO $$ BEGIN
              IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
                GRANT SELECT, INSERT ON {table} TO axar_app;
              END IF;
            END $$""")


def downgrade():
    op.drop_index("ix_sync_outbox_group_proof", table_name="sync_outbox")
    op.drop_column("sync_outbox", "group_proof_next_at")
    op.drop_column("sync_outbox", "group_proof_status")
    op.drop_table("sale_group_proofs")
    op.drop_table("sale_group_receipt_proofs")
