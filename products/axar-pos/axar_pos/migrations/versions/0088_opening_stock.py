"""Explicit, separate opening-stock evidence and one decision per intent."""
import sqlalchemy as sa
from alembic import op
revision = '0088'
down_revision = '0086'
branch_labels = None
depends_on = None


def upgrade():
    op.create_index('uq_warehouse_tenant_id','warehouses',['tenant_id','id'],unique=True)
    op.create_table('stock_opening_intents',
        sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('tenant_id',sa.String(64),sa.ForeignKey('tenants.id'),nullable=False),
        sa.Column('warehouse_id',sa.Integer(),sa.ForeignKey('warehouses.id'),nullable=False),
        sa.Column('request_key',sa.String(64),nullable=False),sa.Column('request_hash',sa.String(64),nullable=False),
        sa.Column('as_of',sa.DateTime(timezone=True),nullable=False),sa.Column('source',sa.String(300),nullable=False),
        sa.Column('lines_json',sa.Text(),nullable=False),sa.Column('total_cents',sa.BigInteger(),nullable=False),
        sa.Column('created_by',sa.String(64),nullable=False),sa.Column('created_at',sa.DateTime(timezone=True),nullable=False),
        sa.UniqueConstraint('tenant_id','request_key',name='uq_stock_opening_request'),
        sa.UniqueConstraint('tenant_id','id','warehouse_id',name='uq_stock_opening_identity'),
        sa.ForeignKeyConstraint(['tenant_id','warehouse_id'],['warehouses.tenant_id','warehouses.id'],name='fk_stock_opening_warehouse_tenant'),
        sa.CheckConstraint('total_cents >= 0 AND length(request_hash)=64',name='ck_stock_opening_value'))
    op.create_index('ix_stock_opening_intents_tenant_id','stock_opening_intents',['tenant_id'])
    op.create_table('stock_opening_decisions',
        sa.Column('intent_id',sa.String(36),primary_key=True),
        sa.Column('tenant_id',sa.String(64),sa.ForeignKey('tenants.id'),nullable=False),
        sa.Column('warehouse_id',sa.Integer(),sa.ForeignKey('warehouses.id'),nullable=False),
        sa.Column('state',sa.String(12),nullable=False),sa.Column('decided_by',sa.String(64),nullable=False),
        sa.Column('decided_at',sa.DateTime(timezone=True),nullable=False),
        sa.ForeignKeyConstraint(['tenant_id','intent_id','warehouse_id'],['stock_opening_intents.tenant_id','stock_opening_intents.id','stock_opening_intents.warehouse_id'],name='fk_stock_opening_intent_identity'),
        sa.CheckConstraint("state IN ('posted','cancelled')",name='ck_stock_opening_decision'))
    op.create_index('ix_stock_opening_decisions_tenant_id','stock_opening_decisions',['tenant_id'])
    op.create_index('uq_stock_opening_posted_warehouse','stock_opening_decisions',['tenant_id','warehouse_id'],unique=True,
                    postgresql_where=sa.text("state='posted'"),sqlite_where=sa.text("state='posted'"))
    if op.get_bind().dialect.name == 'postgresql':
        for table in ('stock_opening_intents','stock_opening_decisions'):
            op.execute(f'ALTER TABLE {table} ENABLE ROW LEVEL SECURITY')
            p="tenant_id=current_setting('app.tenant_id',true)"
            op.execute(f'CREATE POLICY tenant_isolation ON {table} USING ({p}) WITH CHECK ({p})')
            op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN GRANT SELECT, INSERT ON {table} TO axar_app; END IF; END $$")


def downgrade():
    if any(op.get_bind().scalar(sa.text(f'SELECT count(*) FROM {table}')) for table in ('stock_opening_decisions','stock_opening_intents')):
        raise RuntimeError('Opening stock evidence exists; retain database and approved backup')
    op.drop_table('stock_opening_decisions')
    op.drop_table('stock_opening_intents')
    op.drop_index('uq_warehouse_tenant_id',table_name='warehouses')
