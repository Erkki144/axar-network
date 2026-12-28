"""Private contract draft/review register; no signature or payroll activation."""
import sqlalchemy as sa
from alembic import op
revision="0091"
down_revision="0086"
branch_labels=None
depends_on=None


def upgrade():
    r="people_contract_revisions"
    a="people_contract_acknowledgments"
    op.create_table(r,
        sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),nullable=False),
        sa.Column("staff_id",sa.String(36),nullable=False),
        sa.Column("series_id",sa.String(36),nullable=False),
        sa.Column("revision",sa.Integer(),nullable=False),
        sa.Column("state",sa.String(16),nullable=False),
        sa.Column("kind",sa.String(16),nullable=False),
        sa.Column("parent_series_id",sa.String(36),nullable=True),
        sa.Column("pay_term_id",sa.String(36),nullable=True),
        sa.Column("content_enc",sa.Text(),nullable=False),
        sa.Column("content_hash",sa.String(64),nullable=False),
        sa.Column("request_key",sa.String(64),nullable=False),
        sa.Column("request_hash",sa.String(64),nullable=False),
        sa.Column("created_by",sa.String(64),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.ForeignKeyConstraint(["tenant_id","staff_id"],["staff.tenant_id","staff.id"]),
        sa.ForeignKeyConstraint(["tenant_id","staff_id","pay_term_id"],
                                ["people_pay_terms.tenant_id","people_pay_terms.staff_id","people_pay_terms.id"]),
        sa.UniqueConstraint("tenant_id","series_id","revision",name="uq_people_contract_revision"),
        sa.UniqueConstraint("tenant_id","staff_id","id",name="uq_people_contract_staff_id"),
        sa.UniqueConstraint("tenant_id","request_key",name="uq_people_contract_request"),
        sa.CheckConstraint("revision >= 1 AND state IN ('draft','review','withdrawn')",name="ck_people_contract_state"),
        sa.CheckConstraint("kind IN ('employment','amendment','termination')",name="ck_people_contract_kind"))
    op.create_table(a,
        sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),nullable=False),
        sa.Column("staff_id",sa.String(36),nullable=False),
        sa.Column("contract_revision_id",sa.String(36),nullable=False),
        sa.Column("content_hash",sa.String(64),nullable=False),
        sa.Column("acknowledged_at",sa.DateTime(timezone=True),nullable=False),
        sa.ForeignKeyConstraint(["tenant_id","staff_id"],["staff.tenant_id","staff.id"]),
        sa.ForeignKeyConstraint(["tenant_id","staff_id","contract_revision_id"],[r+".tenant_id",r+".staff_id",r+".id"]),
        sa.UniqueConstraint("tenant_id","staff_id","contract_revision_id",name="uq_people_contract_ack"))
    for t in (r,a):
        op.create_index(f"ix_{t}_tenant_id",t,["tenant_id"])
        if op.get_bind().dialect.name=="postgresql":
            p="tenant_id = current_setting('app.tenant_id', true)"
            op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
            op.execute(f"CREATE POLICY tenant_isolation ON {t} USING ({p}) WITH CHECK ({p})")
            op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN GRANT SELECT, INSERT ON {t} TO axar_app; END IF; END $$")


def downgrade():
    for t in ("people_contract_acknowledgments","people_contract_revisions"):
        if op.get_bind().scalar(sa.text(f"SELECT count(*) FROM {t}")):
            raise RuntimeError("Private contract evidence exists; retain database and approved backup")
        op.drop_table(t)
