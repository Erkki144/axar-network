"""F103: a variant sold offline before it had a recipe of its own, arriving after it got one.

Until its own first recipe the variant followed its base, so the late sale takes what the base takes
and never stops the stock of the whole company. Two apps (till and centre). SQLite and PostgreSQL (RLS)."""

from datetime import timedelta

import pytest
from sqlalchemy import text

from axar_pos.db import make_engine
from axar_pos.models import Product
from test_first_recipe_day import works
from test_inventory import KG, deliver, inv, recon, stock_of  # noqa: F401
from test_offline_sale_time import failed_checks, sync_after
from test_offline_sync import central, edge  # noqa: F401 - fixtures
from test_product_variants import make_oat_latte

BASE_TAKES, OWN_TAKES = 200_000, 300_000          # potato per portion: 0.2 kg and 0.3 kg


def recipe(inv, product_id, day, qty):
    r = inv["m"].post("/api/v1/inventory/recipes", {
        "product_id": product_id, "valid_from": day, "lines": [{"item_id": inv["potato"], "qty_micro": qty}]})
    assert r.status_code == 201, r.text


def forget(inv, *sql):
    """Rows as an older release left them (the owner of the database, past the append-only guard)."""
    owner = inv["settings"].admin_database_url
    engine = make_engine(owner) if owner else inv["app"].state.engine
    with engine.begin() as c:
        for q in sql:
            c.execute(text(q))
    if owner:
        engine.dispose()


def r9(inv):
    checks = inv["m"].get("/api/v1/admin/reconciliation").json()["checks"]
    return next(c for c in checks if c["check"] == "R9.stock_consumption")


@pytest.fixture
def late(edge, central, a, inv, clock):  # noqa: F811
    """10 March: the base is stocked as ``base`` says and the offline till sells two of the variant.
    11 March: the variant gets its own recipe, ``then`` happens, and only then the sale arrives."""
    deliver(inv)
    kohv = a.product_id("KOHV")

    def run(base, then=lambda kohv: None, history=True):
        if base == "recipe":
            recipe(inv, kohv, "2026-03-10", BASE_TAKES)
        elif base == "item":
            r = inv["m"].post("/api/v1/inventory/sell-item",
                              {"product_id": kohv, "item_id": None, "new_item": {"name": "Kohv pudelis"}})
            assert r.status_code == 200, r.text
            inv["bottle"] = r.json()["stock_item_id"]
        oat = make_oat_latte(a)[1]
        with edge.app.state.session_factory.begin() as s:
            s.add(Product(tenant_id="t-a", sku=oat["sku"], name=oat["name"], price_cents=300))
        clock.at += timedelta(hours=1)
        edge.open_drawer(0)
        assert edge.sell([(oat["sku"], 2)], 1000).status_code == 201
        clock.at += timedelta(hours=24)
        recipe(inv, oat["id"], "2026-03-11", OWN_TAKES)
        then(kohv)
        if not history:                                       # set up before the history was kept (F107)
            forget(inv, "DELETE FROM product_stock_settings")
        sync_after(edge, central, clock, 1)
        return oat

    return run


@pytest.mark.parametrize("history", [True, False])
@pytest.mark.parametrize("base", ["recipe", "item"])
def test_a_sale_from_before_the_variants_own_recipe_takes_what_the_base_takes(late, a, inv, base, history):
    # the base's own next recipe, from 11 March, does not count for a sale of 10 March
    oat = late(base, lambda kohv: recipe(inv, kohv, "2026-03-11", 900_000) if base == "recipe" else None, history)
    assert works(inv)
    left = 10 * KG - (2 * BASE_TAKES if base == "recipe" else 0)
    assert stock_of(inv, inv["potato"])["qty_micro"] == left
    if base == "item":
        assert stock_of(inv, inv["bottle"])["qty_micro"] == -2 * KG       # two pieces; none were delivered
    assert a.sell([(oat["sku"], 1)], 1000).status_code == 201             # from now on its own recipe
    assert works(inv) and stock_of(inv, inv["potato"])["qty_micro"] == left - OWN_TAKES
    recon(inv)
    assert r9(inv)["status"] == "ok" and failed_checks(inv["app"]) == []


@pytest.mark.parametrize("history", [True, False])
def test_a_base_that_is_no_longer_stocked_gives_what_it_did_or_the_sale_is_shown(late, inv, history):
    def unlink(kohv):
        r = inv["m"].post("/api/v1/inventory/sell-item", {"product_id": kohv, "item_id": None})
        assert r.status_code == 200 and r.json()["stock_mode"] == "none", r.text

    late("item", unlink, history)
    assert works(inv) and stock_of(inv, inv["potato"])["qty_micro"] == 10 * KG
    if history:                                                               # it is known what was linked then
        assert stock_of(inv, inv["bottle"])["qty_micro"] == -2 * KG
    assert r9(inv)["pending_count"] == (0 if history else 1) and failed_checks(inv["app"]) == []


@pytest.mark.parametrize("history", [True, False])
def test_a_base_that_was_never_stocked_gives_nothing(late, inv, history):
    late("none", history=history)
    assert works(inv) and stock_of(inv, inv["potato"])["qty_micro"] == 10 * KG
    assert r9(inv)["status"] == "ok" and failed_checks(inv["app"]) == []


@pytest.mark.parametrize("history", [True, False])
def test_a_base_stocked_only_after_the_sale_is_not_its_source(late, inv, clock, history):
    def link(kohv):
        clock.at += timedelta(minutes=5)
        r = inv["m"].post("/api/v1/inventory/sell-item",
                          {"product_id": kohv, "item_id": None, "new_item": {"name": "Kohv pudelis"}})
        inv["bottle"] = r.json()["stock_item_id"]

    late("none", link, history)
    assert works(inv) and failed_checks(inv["app"]) == []
    assert inv["m"].get(f"/api/v1/inventory/items/{inv['bottle']}/card").json() == []


def test_one_receipt_with_goods_stocked_then_and_goods_stocked_later_is_not_an_error(edge, central, a, inv, clock):  # noqa: F811
    """F104: the line that had nothing to take yet is shown for review; a really missing line still fails."""
    deliver(inv)
    recipe(inv, a.product_id("SAI"), "2026-03-10", BASE_TAKES)
    edge.open_drawer(0)
    assert edge.sell([("KOHV", 1), ("SAI", 1)], 1000).status_code == 201
    clock.at += timedelta(hours=24)
    recipe(inv, a.product_id("KOHV"), "2026-03-11", OWN_TAKES)
    sync_after(edge, central, clock, 1)
    assert works(inv) and stock_of(inv, inv["potato"])["qty_micro"] == 10 * KG - BASE_TAKES
    assert r9(inv)["status"] == "ok"
    # the same sale as the centre kept it until 26.12: taken from stock without a plan
    forget(inv, "DELETE FROM sale_consumption_plans", "UPDATE sales SET consumption_planned = false")
    found = r9(inv)
    assert (found["status"], found["pending_count"], found["pending"][0]["missing_lines"]) == ("warning", 1, [1]), found
    recipe(inv, a.product_id("KOHV"), "2026-03-10", OWN_TAKES)          # had this been valid, the line would be missing
    assert r9(inv)["status"] == "fail" and r9(inv)["problems"][0]["missing_lines"] == [1]


def test_a_variant_marked_for_a_recipe_that_does_not_exist_still_stops_for_a_person(a, inv):
    """Broken set-up is not the same as an early sale: it is never passed over in silence."""
    deliver(inv)
    recipe(inv, a.product_id("KOHV"), "2026-03-10", BASE_TAKES)
    oat = make_oat_latte(a)[1]
    with inv["app"].state.session_factory.begin() as s:
        s.get(Product, oat["id"]).stock_mode = "recipe"
    a.open_drawer()
    assert a.sell([(oat["sku"], 1)], 1000).status_code == 201
    assert not works(inv) and stock_of(inv, inv["potato"])["qty_micro"] == 10 * KG
