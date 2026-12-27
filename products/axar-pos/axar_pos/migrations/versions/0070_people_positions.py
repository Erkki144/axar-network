"""Stable job identities and links; historical source rows are not rewritten."""
import sqlalchemy as sa
from alembic import op
import unicodedata,uuid
revision="0070"
down_revision="0069"
branch_labels=None
depends_on=None

def backfill(conn):
    records=[]
    for table,field in (("people_pay_terms","term_id"),("people_work_revisions","work_revision_id")):
        for r in conn.execute(sa.text(f"SELECT id,tenant_id,staff_id,position,created_at FROM {table} WHERE position <> '*' ORDER BY created_at,id")).mappings():
            records.append((r,field))
    jobs={}
    for r,field in records:
        name=r["position"].strip();key=unicodedata.normalize("NFC",name).casefold()
        identity=(r["tenant_id"],key)
        if identity not in jobs:
            pid=str(uuid.uuid5(uuid.NAMESPACE_URL,f"axar.people.position:{r['tenant_id']}:{key}"))
            conn.execute(sa.text("INSERT INTO people_positions(id,tenant_id,name,active,revision,created_at,request_key,request_hash) VALUES (:id,:tenant,:name,true,1,:at,:key,:hash)"),
                         {"id":pid,"tenant":r["tenant_id"],"name":name,"at":r["created_at"],"key":str(uuid.uuid4()),"hash":"legacy"})
            conn.execute(sa.text("INSERT INTO people_position_aliases(id,tenant_id,position_id,name,name_key,created_at) VALUES (:id,:tenant,:pid,:name,:key,:at)"),
                         {"id":str(uuid.uuid4()),"tenant":r["tenant_id"],"pid":pid,"name":name,"key":key,"at":r["created_at"]})
            jobs[identity]=pid
        conn.execute(sa.text(f"INSERT INTO people_position_links(id,tenant_id,staff_id,position_id,{field}) VALUES (:id,:tenant,:staff,:pid,:ref)"),
                     {"id":str(uuid.uuid4()),"tenant":r["tenant_id"],"staff":r["staff_id"],"pid":jobs[identity],"ref":r["id"]})
    # Existence only: never choose an arbitrary conflicting historical term.
    duplicate=conn.scalar(sa.text("""SELECT EXISTS (SELECT 1
        FROM people_pay_terms t JOIN people_position_links l ON l.tenant_id=t.tenant_id AND l.term_id=t.id
        GROUP BY t.tenant_id,t.staff_id,t.location_id,l.position_id,t.effective_at HAVING count(*)>1)"""))
    if duplicate:raise RuntimeError("position normalization would merge conflicting historic pay terms; review before migration")

def upgrade():
    op.create_table("people_positions",sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),nullable=False),
        sa.Column("name",sa.String(100),nullable=False),sa.Column("active",sa.Boolean(),nullable=False),
        sa.Column("revision",sa.Integer(),nullable=False),sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("request_key",sa.String(64),nullable=False),sa.Column("request_hash",sa.String(64),nullable=False),
        sa.UniqueConstraint("tenant_id","id",name="uq_people_position_id"),sa.UniqueConstraint("tenant_id","request_key",name="uq_people_position_request"))
    op.create_table("people_position_aliases",sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),nullable=False),
        sa.Column("position_id",sa.String(36),nullable=False),sa.Column("name",sa.String(100),nullable=False),
        sa.Column("name_key",sa.String(200),nullable=False),sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),
        sa.ForeignKeyConstraint(["tenant_id","position_id"],["people_positions.tenant_id","people_positions.id"]),
        sa.UniqueConstraint("tenant_id","name_key",name="uq_people_position_alias"))
    op.create_table("people_position_links",sa.Column("id",sa.String(36),primary_key=True),
        sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),nullable=False),
        sa.Column("staff_id",sa.String(36),nullable=False),sa.Column("position_id",sa.String(36),nullable=False),
        sa.Column("term_id",sa.String(36)),sa.Column("work_revision_id",sa.String(36)),
        sa.ForeignKeyConstraint(["tenant_id","position_id"],["people_positions.tenant_id","people_positions.id"]),
        sa.ForeignKeyConstraint(["tenant_id","staff_id","term_id"],["people_pay_terms.tenant_id","people_pay_terms.staff_id","people_pay_terms.id"]),
        sa.ForeignKeyConstraint(["tenant_id","staff_id","work_revision_id"],["people_work_revisions.tenant_id","people_work_revisions.staff_id","people_work_revisions.id"]),
        sa.UniqueConstraint("tenant_id","term_id",name="uq_people_position_term"),
        sa.UniqueConstraint("tenant_id","work_revision_id",name="uq_people_position_work"),
        sa.CheckConstraint("(term_id IS NULL) <> (work_revision_id IS NULL)",name="ck_people_position_link"))
    op.create_table("people_planning_settings",sa.Column("tenant_id",sa.String(64),sa.ForeignKey("tenants.id"),primary_key=True),
        sa.Column("default_start_minutes",sa.Integer(),nullable=False),sa.Column("default_duration_minutes",sa.Integer(),nullable=False),
        sa.Column("revision",sa.Integer(),nullable=False),sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False),
        sa.Column("updated_by",sa.String(64),nullable=False),
        sa.CheckConstraint("default_start_minutes >= 0 AND default_start_minutes < 1440 AND default_duration_minutes > 0 AND default_duration_minutes <= 1440",name="ck_people_planning_defaults"))
    if op.get_bind().dialect.name=="postgresql":
        p="tenant_id = current_setting('app.tenant_id', true)"
        op.execute("ALTER TABLE people_planning_settings ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON people_planning_settings USING ({p}) WITH CHECK ({p})")
        op.execute("DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN GRANT SELECT, INSERT, UPDATE ON people_planning_settings TO axar_app; END IF; END $$")
    backfill(op.get_bind())
    for t in ("people_positions","people_position_aliases","people_position_links"):
        op.create_index(f"ix_{t}_tenant_id",t,["tenant_id"])
        if op.get_bind().dialect.name=="postgresql":
            p="tenant_id = current_setting('app.tenant_id', true)"
            op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
            op.execute(f"CREATE POLICY tenant_isolation ON {t} USING ({p}) WITH CHECK ({p})")
            priv="SELECT, INSERT, UPDATE" if t=="people_positions" else "SELECT, INSERT"
            op.execute(f"DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='axar_app') THEN GRANT {priv} ON {t} TO axar_app; END IF; END $$")

def downgrade():
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM people_positions")):
        raise RuntimeError("Position identity evidence exists; retain database and approved backup")
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM people_planning_settings")):raise RuntimeError("Planning settings evidence exists; retain database")
    for t in ("people_planning_settings","people_position_links","people_position_aliases","people_positions"):op.drop_table(t)
