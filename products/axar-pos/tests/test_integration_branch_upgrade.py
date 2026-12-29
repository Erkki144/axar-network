"""All accepted additive migration lineages must join without losing business settings."""
import pytest
from sqlalchemy import create_engine, text

from test_migration_late_cost_shares import PG_ONLY, _migrate


@PG_ONLY
@pytest.mark.parametrize('previous', ['0082', '0084', '0060'])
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
            else:
                location = conn.scalar(text("INSERT INTO locations(tenant_id,code,name) "
                                            "VALUES ('integration-fixture','L1','Synthetic outlet') RETURNING id"))
                conn.execute(text("INSERT INTO menu_drafts(tenant_id,location_id,version,layout,updated_by,updated_at) "
                                  "VALUES ('integration-fixture',:location,3,:layout,'test',CURRENT_TIMESTAMP)"),
                             {'location': location, 'layout': '{"groups":[],"placements":[]}'})
                query = "SELECT layout FROM menu_drafts WHERE tenant_id='integration-fixture'"
            before = conn.scalar(text(query))
        head, tables = _migrate(owner, 'head')
        assert head == '0100'
        assert {'cost_limits', 'people_planning_settings', 'receiving_sources', 'stock_transfer_batches',
                'stock_transfer_intents', 'supplier_invoice_notes', 'supplier_credits', 'menu_drafts', 'menu_publications', 'catering_drafts', 'catering_draft_revisions'} <= tables
        with engine.connect() as conn:
            assert conn.scalar(text(query)) == before
            assert conn.scalar(text("SELECT name FROM tenants WHERE id='integration-fixture'")) == 'Synthetic bistro'
            assert set(conn.scalars(text('SELECT version_num FROM alembic_version'))) == {'0100'}
    finally:
        engine.dispose()
