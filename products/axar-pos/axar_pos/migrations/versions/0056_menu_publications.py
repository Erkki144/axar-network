"""Independent outlet menu draft + immutable publication, G2 #40.

Additive; no changes to products, stock, price or historical sales. 0056 is
reserved on the isolated 0055 stack; reparent to the final predecessor if the
reserved 0053/0054 branches integrate first. No parallel Alembic heads.
"""
import sqlalchemy as sa
from alembic import op

revision = '0056'
down_revision = '0055'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('menu_drafts',
        sa.Column('tenant_id', sa.String(64), sa.ForeignKey('tenants.id'), primary_key=True),
        sa.Column('location_id', sa.Integer(), sa.ForeignKey('locations.id'), primary_key=True),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('layout', sa.Text(), nullable=False),
        sa.Column('updated_by', sa.String(64), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint('version > 0', name='ck_menu_draft_version'))
    op.create_table('menu_publications',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('tenant_id', sa.String(64), sa.ForeignKey('tenants.id'), nullable=False),
        sa.Column('location_id', sa.Integer(), sa.ForeignKey('locations.id'), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('layout', sa.Text(), nullable=False),
        sa.Column('layout_hash', sa.String(64), nullable=False),
        sa.Column('published_by', sa.String(64), nullable=False),
        sa.Column('published_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('tenant_id', 'location_id', 'revision', name='uq_menu_publication_revision'),
        sa.CheckConstraint('revision > 0', name='ck_menu_publication_revision'))
    op.create_index('ix_menu_publications_tenant_id', 'menu_publications', ['tenant_id'])
    if op.get_bind().dialect.name == 'postgresql':
        for table in ('menu_drafts', 'menu_publications'):
            op.execute(f'ALTER TABLE {table} ENABLE ROW LEVEL SECURITY')
            policy = "tenant_id = current_setting('app.tenant_id', true)"
            op.execute(f'CREATE POLICY tenant_isolation ON {table} USING ({policy}) WITH CHECK ({policy})')
        op.execute("""DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN
            GRANT SELECT, INSERT, UPDATE ON menu_drafts TO axar_app;
            GRANT SELECT, INSERT ON menu_publications TO axar_app;
            GRANT USAGE, SELECT ON SEQUENCE menu_publications_id_seq TO axar_app;
          END IF;
        END $$""")


def downgrade():
    op.drop_table('menu_publications')
    op.drop_table('menu_drafts')
