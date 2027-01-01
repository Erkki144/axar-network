"""F134: fail closed on actual pilot database privileges before modification."""
import base64

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from axar_pos import api
from axar_pos.config import Settings

KEY = base64.urlsafe_b64encode(bytes(range(32))).decode()  # synthetic only


def test_pilot_demo_seed_is_refused_before_any_connection(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("pilot tried to connect before rejecting demo seed")
    monkeypatch.setattr(api, "make_engine", forbidden)
    with pytest.raises(RuntimeError, match="demo data"):
        api.create_app(Settings(
            database_url="postgresql+psycopg://app@localhost/test",
            admin_database_url="postgresql+psycopg://admin@localhost/test",
            secret_key=KEY, profile="pilot", seed_demo_data=True))


@pytest.mark.parametrize("role", ["owner", "owner_set_role"])
def test_pilot_rejects_actual_privileged_login_before_migration(database_urls, monkeypatch, role):
    app_url, owner_url = database_urls
    if not owner_url:
        pytest.skip("actual PostgreSQL role test")
    # Distinct text does not mean distinct accounts. SET ROLE must not hide
    # a privileged session login either.
    alias = make_url(owner_url).update_query_dict(
        {"application_name": "synthetic-pilot-probe"} if role == "owner"
        else {"options": "-c role=axar_app"}).render_as_string(hide_password=False)
    assert alias != owner_url
    def forbidden(*args, **kwargs):
        pytest.fail("pilot tried to migrate before rejecting elevated runtime login")
    monkeypatch.setattr(api, "init_db", forbidden)
    with pytest.raises(RuntimeError, match="runtime database role"):
        api.create_app(Settings(database_url=alias, admin_database_url=owner_url,
                                secret_key=KEY, profile="pilot"))



@pytest.mark.parametrize("owns", ["database", "table"])
def test_pilot_rejects_non_superuser_with_ownership(database_urls, monkeypatch, owns):
    app_url, owner_url = database_urls
    if not owner_url:
        pytest.skip("actual PostgreSQL ownership test")
    # Only the disposable database/table is changed. The shared test role is
    # never granted any additional cluster permissions.
    owner = create_engine(owner_url, isolation_level="AUTOCOMMIT")
    try:
        with owner.connect() as c:
            if owns == "database":
                db = make_url(owner_url).database
                c.exec_driver_sql(f'ALTER DATABASE "{db}" OWNER TO axar_app')
            else:
                c.exec_driver_sql("CREATE TABLE synthetic_ownership_probe (id int)")
                c.exec_driver_sql("ALTER TABLE synthetic_ownership_probe OWNER TO axar_app")
        def forbidden(*args, **kwargs):
            pytest.fail("pilot tried to migrate before rejecting ownership")
        monkeypatch.setattr(api, "init_db", forbidden)
        with pytest.raises(RuntimeError, match="runtime database role"):
            api.create_app(Settings(database_url=app_url, admin_database_url=owner_url,
                                    secret_key=KEY, profile="pilot"))
    finally:
        owner.dispose()


def test_pilot_allows_actual_non_owner_role_and_retains_rls(database_urls):
    app_url, owner_url = database_urls
    if not owner_url:
        pytest.skip("actual PostgreSQL role test")
    app = api.create_app(Settings(database_url=app_url, admin_database_url=owner_url,
                                  secret_key=KEY, profile="pilot", setup_code="test-only"))
    try:
        from axar_pos.models import Tenant, Product
        from axar_pos.db import bind_tenant
        with app.state.session_factory.begin() as s:
            s.add_all([Tenant(id="t-a", name="A"), Tenant(id="t-b", name="B")])
            s.flush()
            s.add_all([Product(tenant_id="t-a", sku="A", name="A", price_cents=100),
                       Product(tenant_id="t-b", sku="B", name="B", price_cents=100)])
        with app.state.request_factory() as s:
            bind_tenant(s, "t-a")
            assert s.execute(text("select current_user, session_user")).one() == ("axar_app", "axar_app")
            assert s.execute(text("select tenant_id, sku from products order by sku")).all() == [("t-a", "A")]
    finally:
        app.state.engine.dispose()
        app.state.admin_engine.dispose()
