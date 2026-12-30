"""All accepted additive migration lineages must join without losing business settings."""
import pytest
from conftest import migration_head
from sqlalchemy import create_engine, text

from test_migration_late_cost_shares import PG_ONLY, _migrate


@PG_ONLY
@pytest.mark.parametrize('previous', ['0082', '0084', '0060', '0087', '0096', '0100'])
def test_join_existing_cost_or_people_lineage_preserves_data(previous, database_urls):
    owner = database_urls[1]
    assert _migrate(owner, previous)[0] == previous
    engine = create_engine(owner)
    try:
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO tenants(id,name) VALUES ('integration-fixture','Synthetic bistro')"))
            if previous == '0082':
                conn.execute(text("INSERT INTO cost_limits(tenant_id,scope,limit_bp,updated_by,updated_at) "
                                  "VALUES ('integration-fixture','all',3250,'test',CURRENT_TIMESTAMP)"))
                query = "SELECT limit_bp FROM cost_limits WHERE tenant_id='integration-fixture'"
            elif previous == '0084':
                conn.execute(text("INSERT INTO people_planning_settings(tenant_id,default_start_minutes,"
                                  "default_duration_minutes,revision,updated_by,updated_at) "
                                  "VALUES ('integration-fixture',480,420,1,'test',CURRENT_TIMESTAMP)"))
                query = "SELECT default_duration_minutes FROM people_planning_settings WHERE tenant_id='integration-fixture'"
            elif previous in ('0087', '0096'):              # a count of the #401 line, begun before the join
                location = conn.scalar(text("INSERT INTO locations(tenant_id,code,name) "
                                            "VALUES ('integration-fixture','L1','Synthetic outlet') RETURNING id"))
                warehouse = conn.scalar(text("INSERT INTO warehouses(tenant_id,location_id,code,name,is_default) "
                                             "VALUES ('integration-fixture',:location,'W1','Synthetic store',true) RETURNING id"),
                                        {'location': location})
                conn.execute(text("INSERT INTO stock_counts(id,tenant_id,warehouse_id,status,as_of,as_you_go,gain_cents,"
                                  "loss_cents,created_by,created_at) VALUES ('count-1','integration-fixture',:warehouse,"
                                  "'draft',CURRENT_TIMESTAMP,true,0,0,'test',CURRENT_TIMESTAMP)"), {'warehouse': warehouse})
                query = "SELECT as_you_go FROM stock_counts WHERE tenant_id='integration-fixture'"
            elif previous == '0100':                         # a catering draft of the PRIME line
                location = conn.scalar(text("INSERT INTO locations(tenant_id,code,name) "
                                            "VALUES ('integration-fixture','L1','Synthetic outlet') RETURNING id"))
                warehouse = conn.scalar(text("INSERT INTO warehouses(tenant_id,location_id,code,name,is_default) "
                                             "VALUES ('integration-fixture',:location,'W1','Synthetic store',true) RETURNING id"),
                                        {'location': location})
                conn.execute(text("INSERT INTO catering_drafts(id,tenant_id,location_id,warehouse_id,created_by,created_at) "
                                  "VALUES ('draft-1','integration-fixture',:location,:warehouse,'test',CURRENT_TIMESTAMP)"),
                             {'location': location, 'warehouse': warehouse})
                product = conn.scalar(text("INSERT INTO products(tenant_id,sku,name,price_cents,tax_category,category,active) "
                                           "VALUES ('integration-fixture','SUPP','Synthetic soup',900,'standard','Muud',true) RETURNING id"))
                conn.execute(text("INSERT INTO price_versions(id,tenant_id,product_id,price_cents,valid_from,status,created_by,"
                                  "created_at) VALUES ('price-1','integration-fixture',:product,950,CURRENT_TIMESTAMP,'approved',"
                                  "'test',CURRENT_TIMESTAMP)"), {'product': product})
                query = ("SELECT d.id || p.price_cents FROM catering_drafts d JOIN price_versions p USING (tenant_id) "
                         "WHERE d.tenant_id='integration-fixture'")
            else:
                location = conn.scalar(text("INSERT INTO locations(tenant_id,code,name) "
                                            "VALUES ('integration-fixture','L1','Synthetic outlet') RETURNING id"))
                conn.execute(text("INSERT INTO menu_drafts(tenant_id,location_id,version,layout,updated_by,updated_at) "
                                  "VALUES ('integration-fixture',:location,3,:layout,'test',CURRENT_TIMESTAMP)"),
                             {'location': location, 'layout': '{"groups":[],"placements":[]}'})
                query = "SELECT layout FROM menu_drafts WHERE tenant_id='integration-fixture'"
            before = conn.scalar(text(query))
        head, tables = _migrate(owner, 'head')
        assert head == migration_head()
        assert {'cost_limits', 'people_planning_settings', 'receiving_sources', 'stock_transfer_batches',
                'stock_transfer_intents', 'supplier_invoice_notes', 'supplier_credits', 'menu_drafts', 'menu_publications', 'catering_drafts', 'catering_draft_revisions', 'catering_menu_revisions', 'catering_offer_revisions', 'catering_offer_marks'} <= tables
        with engine.connect() as conn:
            assert conn.scalar(text(query)) == before
            columns = conn.execute(text("SELECT table_name, column_name FROM information_schema.columns "
                                        "WHERE table_schema='public'")).all()
            assert {('stock_counts', 'as_you_go'), ('stock_count_lines', 'counted_at'), ('price_versions', 'follows_base'),
                    ('devices', 'goods_at'), ('catering_draft_revisions', 'payload_hash')} <= set(map(tuple, columns))
            if previous == '0100':                           # a price from before the join is a price, not "the base again"
                assert conn.scalar(text("SELECT follows_base FROM price_versions")) is False
            assert conn.scalar(text("SELECT name FROM tenants WHERE id='integration-fixture'")) == 'Synthetic bistro'
            assert set(conn.scalars(text('SELECT version_num FROM alembic_version'))) == {migration_head()}
    finally:
        engine.dispose()
