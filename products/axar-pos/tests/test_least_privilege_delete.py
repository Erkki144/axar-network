"""A1 (#60 night 18.12): the app role may DELETE only where the app deletes rows.

Found by reading every delete in the code (the per-statement recorder saw 4 of them; the 5th,
product_barcodes, is exercised below): the app deletes in exactly 5 tables. staff_roles is not one:
a role taken away is marked ended, its row stays (F112). Any other DELETE grant is unused attack surface (a bug or stolen
app credentials could erase drawer sessions, refund state or counters). This contract fails
when a new table gets DELETE without being added here on purpose. PostgreSQL only."""

import os

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from test_postgres import app_conn

pytestmark = pytest.mark.skipif(not os.environ.get("AXAR_TEST_PG"), reason="PostgreSQL only (set AXAR_TEST_PG)")

# form_answers (F116): a refused save frees its key, and answers older than two days go
# product_extras (0105): an extra taken off a product; dish_pictures (0108): a picture taken off or replaced
# discount_scopes (0111): where a discount holds is written anew
LATER = {"form_answers", "product_extras", "dish_pictures", "discount_scopes"}  # tables made after 0036
APP_DELETES = LATER | {"kitchen_routes", "order_lines", "product_availability", "product_barcodes", "staff_register_grants"}
REVOKED = ("approvals", "dining_tables", "drawer_sessions", "kitchen_tickets", "locations", "orders", "products",
           "refund_allocations", "sale_refund_state", "staff", "staff_roles", "tenant_counters", "registers")


def test_app_role_has_delete_exactly_where_the_app_deletes(app):
    with app_conn(app, "t-a") as c:
        have = {t for (t,) in c.execute(text(
            "SELECT table_name FROM information_schema.table_privileges "
            "WHERE grantee = 'axar_app' AND privilege_type = 'DELETE' AND table_schema = current_schema()"))}
    assert have == APP_DELETES


@pytest.mark.parametrize("table", REVOKED)
def test_app_role_cannot_delete(a, app, table):
    a.open_drawer()
    assert a.sell([("KOHV", 1)], 250).status_code == 201
    with app_conn(app, "t-a") as c:
        with pytest.raises(ProgrammingError, match="permission denied"):
            c.execute(text(f"DELETE FROM {table}"))


def test_kept_delete_still_works_through_the_app_replacing_barcodes(a, app):
    """The one kept DELETE that no other test reaches: saving a product card with new barcodes
    deletes the old barcode rows as the app role. Over-revoking would turn this into a 500."""
    from test_catalog_pricing import MARI, mgr, new_product

    p = new_product(a, sku="BAR1", barcodes=["4740000000017", "4740000000024"])["product"]
    r = mgr(a, MARI).put(f"/api/v1/catalog/products/{p['id']}", {"version": p["version"], "barcodes": ["4740000000031"]})
    assert r.status_code == 200, r.text
    with app.state.session_factory() as s:
        codes = {c for (c,) in s.execute(text("SELECT code FROM product_barcodes WHERE product_id = :p"), {"p": p["id"]})}
    assert codes == {"4740000000031"}


def test_new_staff_still_gets_roles_without_delete(a):
    r = a.as_role("owner").post("/api/v1/admin/staff", {"display_name": "Uus", "roles": [{"role": "cashier"}]})
    assert r.status_code in (200, 201), r.text


def test_downgrade_gives_delete_back_and_upgrade_takes_it_again(database_urls):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine

    from axar_pos.db import MIGRATIONS

    _, admin_url = database_urls
    eng = create_engine(admin_url)

    def migrate(rev, down=False):
        with eng.begin() as c:
            cfg = Config()
            cfg.set_main_option("script_location", str(MIGRATIONS))
            cfg.attributes["connection"] = c
            (command.downgrade if down else command.upgrade)(cfg, rev)

    def deletable():
        with eng.begin() as c:
            return {t for (t,) in c.execute(text(
                "SELECT table_name FROM information_schema.role_table_grants "
                "WHERE grantee = 'axar_app' AND privilege_type = 'DELETE'"))}

    migrate("head")
    assert deletable() == APP_DELETES
    migrate("0036", down=True)
    assert deletable() == APP_DELETES - LATER | set(REVOKED)
    migrate("head")
    assert deletable() == APP_DELETES
    eng.dispose()
