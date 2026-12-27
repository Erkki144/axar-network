"""0071 / 0072 never go down over what a receipt says (PRIME's review of #366); an unused database still can."""

import os

import pytest
from sqlalchemy import text
from test_extras import cash, ln, new_extra
from test_migration_late_cost_shares import _migrate

pytestmark = pytest.mark.skipif(not os.environ.get("AXAR_TEST_PG"), reason="PostgreSQL migrations")


def version(app):
    with app.state.admin_engine.connect() as c:
        return c.scalar(text("SELECT version_num FROM alembic_version"))


def state(a, sale):
    return (a.get(f"/api/v1/sales/{sale['id']}").json(), a.get(f"/api/v1/sales/{sale['id']}/receipt.txt").text,
            a.get("/api/v1/kitchen/tickets").json())


def test_a_receipt_with_an_extra_keeps_the_database_where_it_is(a, app, database_urls):
    milk = new_extra(a)
    a.open_drawer()
    sale = cash(a, ln(a, "KOHV", 1, [milk])).json()
    at, before = version(app), state(a, sale)
    with pytest.raises(RuntimeError, match="0072 downgrade refused"):
        _migrate(database_urls[1], "0071", down=True)
    assert (version(app), state(a, sale)) == (at, before)
    assert "+ Kaerapiim" in before[1]


def test_a_receipt_with_a_table_number_keeps_the_database_where_it_is(a, app, database_urls):
    from test_sale_marker import cash as sell

    a.open_drawer()
    sale = sell(a, "A12").json()
    at, before = version(app), state(a, sale)
    with pytest.raises(RuntimeError, match="0071 downgrade refused"):
        _migrate(database_urls[1], "0060", down=True)
    assert (version(app), state(a, sale)) == (at, before)               # 0072 did not go down alone either
    assert "Laud / tunnus A12" in before[1]


def test_a_database_that_never_used_them_goes_down_and_up(a, app, database_urls):
    a.open_drawer()
    sale = a.sell([("SAI", 1)], 500).json()
    before = state(a, sale)
    assert _migrate(database_urls[1], "0060", down=True)[0] == "0060"
    _migrate(database_urls[1], "head")
    assert state(a, sale) == before
