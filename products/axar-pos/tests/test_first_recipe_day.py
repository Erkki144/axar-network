"""F70: the first recipe of an offer never stops the stock of the whole company.
SQLite and PostgreSQL (RLS)."""

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select

from axar_pos import events
from axar_pos.models import EventConsumer, Recipe
from test_inventory import GROSS_10_NET, KG, deliver, inv, recon, run_worker, stock_of  # noqa: F401
from test_offline_sale_time import failed_checks, sync_after
from test_offline_sync import central, edge  # noqa: F401 - fixtures

AFTER_MIDNIGHT = datetime(2026, 3, 10, 23, 30, tzinfo=timezone.utc)      # 01:30 on 11 March in Tallinn


def save(inv, day, product="supp"):
    return inv["m"].post("/api/v1/inventory/recipes", {
        "product_id": inv[product], "valid_from": day, "lines": [{"item_id": inv["potato"], "qty_micro": 200_000}]})


def works(inv):
    """The stock queue of the company is not stuck, however often the worker comes back."""
    for _ in range(events.MAX_ATTEMPTS + 1):
        run_worker(inv)
        inv["settings"].clock.at += events.BACKOFF_MAX
    with inv["app"].state.session_factory() as s:
        c = s.get(EventConsumer, ("stock.consume", "t-a"))
        return c.blocked_at is None and c.failing_seq is None


def test_a_recipe_saved_after_midnight_works_for_the_day_that_still_runs(a, inv):
    inv["settings"].business_day_cutoff_hour = 4
    inv["settings"].clock.at = AFTER_MIDNIGHT
    deliver(inv)
    r = save(inv, "2026-03-11")                                   # what the office sends: the calendar day
    assert (r.status_code, r.json()["valid_from"]) == (201, "2026-03-10"), r.text
    a.open_drawer()
    assert a.sell([("SUPP", 1)], GROSS_10_NET).status_code == 201
    assert works(inv) and stock_of(inv, inv["potato"])["qty_micro"] == 10 * KG - 200_000
    recon(inv)


def test_a_sale_from_before_the_first_recipe_arriving_late_takes_nothing_and_stops_nothing(edge, central, a, inv, clock):  # noqa: F811
    deliver(inv)
    edge.open_drawer(0)
    assert edge.sell([("KOHV", 1)], 1000).status_code == 201       # 10 March, the till is offline
    clock.at += timedelta(hours=24)
    inv["kohv"] = a.product_id("KOHV")
    assert save(inv, "2026-03-11", "kohv").status_code == 201
    sync_after(edge, central, clock, 1)
    assert works(inv) and stock_of(inv, inv["potato"])["qty_micro"] == 10 * KG
    recon(inv)
    assert failed_checks(inv["app"]) == []


def test_the_first_recipe_cannot_start_later_but_the_next_one_can(a, inv):
    deliver(inv)
    r = save(inv, "2026-03-11")
    assert (r.status_code, r.json()["error"]) == (422, "invalid_inventory"), r.text
    a.open_drawer()
    a.sell([("SUPP", 1)], GROSS_10_NET)                            # the refused recipe changed nothing
    assert works(inv) and stock_of(inv, inv["potato"])["qty_micro"] == 10 * KG
    inv["settings"].clock.at = datetime(2026, 3, 10, 10, 0, tzinfo=timezone.utc)
    assert save(inv, "2026-03-10").status_code == 201
    assert save(inv, "2026-03-12").json()["valid_from"] == "2026-03-12"
    with inv["app"].state.session_factory() as s:
        assert [r.valid_from for r in s.scalars(select(Recipe).order_by(Recipe.version))] == \
            [date(2026, 3, 10), date(2026, 3, 12)]
