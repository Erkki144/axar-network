"""What two development lines built apart and only meets in one product (29.12): prices of a place with the published
menu and catering, counts with the opening balance. Each line's own tests stay with their subject."""

from __future__ import annotations

from datetime import timedelta

import pytest

from axar_pos import catalog
from test_catalog_pricing import MARI, mgr, outlet_id, till, two_outlets  # noqa: F401
from test_inventory import KG, inv, recon, stock_of  # noqa: F401
from test_opening_stock import paper, post, prepare
from test_place_prices import accept, ask, row, soup  # noqa: F401


def everywhere(a, pid, code, register, warehouse):
    """The price of one product at one place, from each view that shows it."""
    place = "Kohvik A sadam" if code == "L2" else None
    usage = next(x for x in mgr(a, MARI).get(f"/api/v1/catalog/products/{pid}/menu-placements").json()["locations"]
                 if x["location_code"] == code)
    place = place or usage["location_name"]
    # a till's price list is asked by register, catering by the warehouse of the place, for a day still to come
    plan = mgr(a, MARI).post("/api/v1/inventory/catering/preview", {
        "warehouse_id": warehouse, "event_date": "2026-03-20", "guests": 1, "costs": {}, "lines": [{"product_id": pid, "count": 1}]})
    assert plan.status_code == 200, plan.text
    return {"till": till(a, register).get("SELJ", {}).get("price_cents"), "card": row(a, pid, place)["price_cents"],
            "where sold": usage["offer"]["price_cents"], "catering": plan.json()["menu"][0]["unit_gross_cents"]}


def test_the_price_of_a_place_is_the_same_in_every_view(a, soup):  # noqa: F811
    l1, l2 = outlet_id(a, "L1"), outlet_id(a, "L2")
    wh = {loc: mgr(a, MARI).post("/api/v1/inventory/warehouses", {"location_id": loc, "code": f"W{loc}", "name": f"Ladu {loc}",
                                                                  "is_default": True}).json()["id"] for loc in (l1, l2)}
    accept(a, ask(a, soup, {"location_id": l2, "price_cents": 790}))
    own_list = row(a, soup, "Kohvik A sadam")["price_list_id"]
    for wanted, there in (({}, 790), ({"price_cents": None}, None), ({"follows_base": True}, 650)):
        if wanted:                                     # own price, then not sold there, then the base price again
            accept(a, ask(a, soup, {"price_list_id": own_list, **wanted}))
        assert set(everywhere(a, soup, "L1", "R1", wh[l1]).values()) == {650}
        assert set(everywhere(a, soup, "L2", "R3", wh[l2]).values()) == {there}, wanted


def test_a_part_of_the_catalogue_says_the_same_as_the_whole(a, soup):  # noqa: F811
    """The menu editor asks for some products only; the group's place in the till's order must not change by that."""
    m = mgr(a, MARI)
    first, last = (m.post("/api/v1/catalog/groups", {"name": n, "parent_id": None, "sort": i}).json()["id"]
                   for i, n in ((1, "Joogid"), (2, "Supid")))
    assert first != last
    assert m.put(f"/api/v1/catalog/products/{soup}", {"group_id": last, "version": m.get(
        f"/api/v1/catalog/products/{soup}").json()["version"]}).status_code == 200
    l2 = outlet_id(a, "L2")
    with a.c.app.state.session_factory() as s:
        now = a.c.app.state.settings.clock()
        whole = next(p for p in catalog.till_catalog(s, "t-a", l2, now) if p["id"] == soup)
        assert catalog.till_catalog(s, "t-a", l2, now, product_ids={soup}) == [whole]
    assert whole["category"] == "Supid" and whole["category_place"] == 1


def count_nothing(inv):  # noqa: F811
    """The shelf of an unused warehouse is counted: nothing there. A count without a difference moves nothing."""
    m = inv["m"]
    cid = m.post("/api/v1/inventory/counts", {"warehouse_id": inv["wh"]}).json()["id"]
    assert m.put(f"/api/v1/inventory/counts/{cid}/lines", {"lines": [
        {"item_id": inv["potato"], "counted_qty_micro": 0, "confirm_zero": True}]}).status_code == 200
    assert m.post(f"/api/v1/inventory/counts/{cid}/post").status_code in (200, 201)


@pytest.mark.parametrize("prepared_first", [False, True])
def test_goods_counted_later_are_not_opened_and_booked_away_in_one_step(inv, clock, prepared_first):  # noqa: F811
    """48 kg were opened as of a moment before the count said 0: the count won at once, the opening said „confirmed“
    and 38,40 € of goods became a stocktake loss nobody had seen."""
    before = paper(inv, clock)
    draft = prepare(inv, before) if prepared_first else None
    clock.at += timedelta(minutes=5)
    count_nothing(inv)
    clock.at += timedelta(minutes=5)
    r = post(inv, draft.json()["id"]) if prepared_first else prepare(inv, before)
    assert r.status_code == 409 and "counted after the opening moment" in r.text, r.text
    assert recon(inv)["stock_value_cents"] == 0
    r = prepare(inv, paper(inv, clock), "opening-after-count")          # as of a moment after the count
    assert r.status_code == 201, r.text
    assert post(inv, r.json()["id"]).status_code == 201
    have = stock_of(inv, inv["potato"])
    assert (have["qty_micro"], have["value_cents"]) == (48 * KG, 3840)
    assert recon(inv)["ok"]
