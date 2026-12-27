"""Append-only first receipt of a device's applied menu revision report."""
import sqlalchemy as sa
from alembic import op

revision = '0057'
down_revision = '0056'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('menu_device_acks',
        sa.Column('device_id', sa.String(36), sa.ForeignKey('devices.id'), primary_key=True),
        sa.Column('publication_id', sa.Integer(), sa.ForeignKey('menu_publications.id'), primary_key=True),
        sa.Column('tenant_id', sa.String(64), sa.ForeignKey('tenants.id'), nullable=False),
        sa.Column('location_id', sa.Integer(), sa.ForeignKey('locations.id'), nullable=False),
        sa.Column('received_at', sa.DateTime(timezone=True), nullable=False))
    op.create_index('ix_menu_device_acks_tenant_id', 'menu_device_acks', ['tenant_id'])
    if op.get_bind().dialect.name == 'postgresql':
        op.execute('ALTER TABLE menu_device_acks ENABLE ROW LEVEL SECURITY')
        policy = "tenant_id = current_setting('app.tenant_id', true)"
        op.execute(f'CREATE POLICY tenant_isolation ON menu_device_acks USING ({policy}) WITH CHECK ({policy})')
        op.execute("""DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
            GRANT SELECT, INSERT ON menu_device_acks TO axar_app;
          END IF;
        END $$""")


def downgrade():
    op.drop_table('menu_device_acks')
