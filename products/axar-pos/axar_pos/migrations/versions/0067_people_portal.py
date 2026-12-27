"""Private employee portal. Existing Staff identity and access privileges retained."""
import sqlalchemy as sa
from alembic import op

revision="0067"
down_revision="0066"
branch_labels=None
depends_on=None

def upgrade():
    op.add_column("staff",sa.Column("credential_kind",sa.String(8),server_default="admin",nullable=False))
    op.create_index("uq_people_work_staff_id","people_work_revisions",["tenant_id","staff_id","id"],unique=True)
    op.create_table("people_portal_invites",
        sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),nullable=False),
        sa.Column("staff_id",sa.String(36),nullable=False),
        sa.Column("email",sa.String(64),nullable=False),
        sa.Column("token_hash",sa.String(64),nullable=False),
        sa.Column("created_by",sa.String(64),nullable=False),
        sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("expires_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("used_at",sa.DateTime(timezone=True)),sa.Column("revoked_at",sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(["tenant_id","staff_id"],["staff.tenant_id","staff.id"]),
        sa.UniqueConstraint("tenant_id","token_hash",name="uq_people_portal_invite_token"))
    op.create_table("people_schedule_acks",
        sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),nullable=False),
        sa.Column("staff_id",sa.String(36),nullable=False),
        sa.Column("work_revision_id",sa.String(36),nullable=False),
        sa.Column("acknowledged_at",sa.DateTime(timezone=True),nullable=False),
        sa.ForeignKeyConstraint(["tenant_id","staff_id","work_revision_id"],
            ["people_work_revisions.tenant_id","people_work_revisions.staff_id","people_work_revisions.id"]),
        sa.UniqueConstraint("tenant_id","staff_id","work_revision_id",name="uq_people_schedule_ack"))
    for table in ("people_portal_invites","people_schedule_acks"):
        op.create_index(f"ix_{table}_tenant_id",table,["tenant_id"])
        if op.get_bind().dialect.name=="postgresql":
            policy="tenant_id = current_setting('app.tenant_id', true)"
            op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({policy}) WITH CHECK ({policy})")
            priv="SELECT, INSERT, UPDATE" if table=="people_portal_invites" else "SELECT, INSERT"
            op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN GRANT {priv} ON {table} TO axar_app; END IF; END $$")

def downgrade():
    conn=op.get_bind()
    if conn.scalar(sa.text("SELECT count(*) FROM people_portal_invites")) or conn.scalar(sa.text("SELECT count(*) FROM people_schedule_acks")) or conn.scalar(sa.text("SELECT count(*) FROM staff WHERE credential_kind='people'")):
        raise RuntimeError("PEOPLE portal evidence exists; retain database and approved backup")
    op.drop_table("people_schedule_acks")
    op.drop_table("people_portal_invites")
    op.drop_index("uq_people_work_staff_id",table_name="people_work_revisions")
    op.drop_column("staff","credential_kind")
