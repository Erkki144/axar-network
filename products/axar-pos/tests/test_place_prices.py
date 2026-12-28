"""Owner 28.12: every place may have its own price of a product, set on the product's card.

What must hold: another place never changes unknowingly, a place can go back to the base price, making a price list
for a place changes no price at any moment, several prices are proposed all or none, and a second person approves.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from axar_pos import catalog
from axar_pos.models import Location, PriceList, PriceVersion, Product
from test_catalog_pricing import JAAN, MARI, approve, mgr, new_product, outlet_id, till, two_outlets  # noqa: F401


@pytest.fixture
def soup(a, two_outlets):  # noqa: F811
    made = new_product(a)
    pid = made["product"]["id"]
    for v in mgr(a, JAAN).get("/api/v1/pricing/prices/pending").json():
        assert approve(a, v["id"]).status_code == 200
    return pid


def card(a, pid):
    return mgr(a, MARI).get(f"/api/v1/catalog/products/{pid}").json()


def row(a, pid, place):
    return next(r for r in card(a, pid)["places"] if place in [x["name"] for x in r["places"]])


def ask(a, pid, *prices, who=MARI, **kw):
    return mgr(a, who).post(f"/api/v1/pricing/products/{pid}/prices", {"prices": list(prices), **kw})


def accept(a, answer):
    """Decided a minute after the decision before it: the clock of the tests stands still by itself."""
    assert answer.status_code == 201, answer.text
    a.c.app.state.settings.clock.at += timedelta(minutes=1)
    for v in answer.json():
        assert approve(a, v["id"]).status_code == 200


def count(a, model, **where):
    with a.c.app.state.session_factory() as s:
        return s.scalar(select(func.count()).select_from(model).filter_by(**where))


def test_one_place_gets_its_own_price_and_the_other_keeps_the_base(a, soup):
    l2 = outlet_id(a, "L2")
    assert row(a, soup, "Kohvik A sadam")["own"] is False
    r = ask(a, soup, {"location_id": l2, "price_cents": 790})
    assert (till(a, "R1")["SELJ"]["price_cents"], till(a, "R3")["SELJ"]["price_cents"]) == (650, 650)     # not decided yet
    assert approve(a, r.json()[0]["id"], MARI).status_code == 403                                          # four eyes
    accept(a, r)
    assert (till(a, "R1")["SELJ"]["price_cents"], till(a, "R3")["SELJ"]["price_cents"]) == (650, 790)
    mine = row(a, soup, "Kohvik A sadam")
    assert (mine["own"], mine["price_cents"], mine["list_name"]) == (True, 790, "Kohvik A sadam")
    accept(a, ask(a, soup, {"price_cents": 700}))                                                          # the base moves
    assert (till(a, "R1")["SELJ"]["price_cents"], till(a, "R3")["SELJ"]["price_cents"]) == (700, 790)


def test_a_place_goes_back_to_the_base_price_and_follows_it(a, soup):
    l2 = outlet_id(a, "L2")
    accept(a, ask(a, soup, {"location_id": l2, "price_cents": 790}))
    pl = row(a, soup, "Kohvik A sadam")["price_list_id"]
    back = ask(a, soup, {"price_list_id": pl, "follows_base": True})
    seen = mgr(a, JAAN).get(f"/api/v1/pricing/prices/{back.json()[0]['id']}/preview").json()["outlets"]
    assert {o["outlet"]: (o["before_cents"], o["after_cents"]) for o in seen if o["affected"]} == {"Kohvik A sadam": (790, 650)}
    accept(a, back)
    assert till(a, "R3")["SELJ"]["price_cents"] == 650
    accept(a, ask(a, soup, {"price_cents": 720}))
    assert till(a, "R3")["SELJ"]["price_cents"] == 720                                                     # follows again
    c = card(a, soup)
    assert next(x for x in c["prices"] if x["price_list_id"] == pl)["override"] is False
    csv = mgr(a, MARI).get("/api/v1/pricing/lists/export").text
    assert next(x for x in csv.splitlines() if x.startswith("SELJ")).endswith(";7,20;")                    # an empty cell, not "ei müüda"


def test_not_sold_at_one_place(a, soup):
    accept(a, ask(a, soup, {"location_id": outlet_id(a, "L2"), "price_cents": None}))
    assert "SELJ" in till(a, "R1") and "SELJ" not in till(a, "R3")


def test_places_that_share_a_list_are_one_row_and_go_apart_without_any_price_changing(a, soup, clock):
    m = mgr(a, MARI)
    pl = m.post("/api/v1/pricing/lists", {"name": "Suvi"}).json()["id"]
    l1, l2 = next(o["id"] for o in m.get("/api/v1/pricing/outlets").json() if o["code"] != "L2"), outlet_id(a, "L2")
    for loc in (l1, l2):
        assert mgr(a, JAAN).put(f"/api/v1/pricing/outlets/{loc}", {"price_list_id": pl}).status_code == 200
    accept(a, ask(a, soup, {"price_list_id": pl, "price_cents": 800}))
    shared = row(a, soup, "Kohvik A sadam")
    assert len(shared["places"]) == 2 and shared["price_cents"] == 800
    clock.at += timedelta(minutes=5)
    waiting = ask(a, soup, {"price_list_id": pl, "price_cents": 820})
    assert m.post(f"/api/v1/pricing/outlets/{l2}/own-list", {}).status_code == 409                         # a proposal would be lost
    accept(a, waiting)
    def ever():
        with a.c.app.state.session_factory() as s:
            p, now = s.get(Product, soup), a.c.app.state.settings.clock()
            moments = [now + timedelta(minutes=m) for m in (-600_000, -10, -7, 0, 1, 600_000)]
            return [catalog.resolve(s, "t-a", p, loc, at, before=b)[0] for loc in (l1, l2) for at in moments for b in (None, now)]
    clock.at += timedelta(minutes=5)
    before = ever()
    assert {None, 800, 820} <= set(before)
    assert m.post(f"/api/v1/pricing/outlets/{l2}/own-list", {}).status_code == 201
    assert ever() == before
    assert m.post(f"/api/v1/pricing/outlets/{l2}/own-list", {}).status_code == 201                         # pressed twice: one list
    assert count(a, PriceList, tenant_id="t-a") == 2
    accept(a, ask(a, soup, {"price_list_id": row(a, soup, "Kohvik A sadam")["price_list_id"], "price_cents": 900}))
    assert (till(a, "R1")["SELJ"]["price_cents"], till(a, "R3")["SELJ"]["price_cents"]) == (820, 900)


def test_all_prices_or_none(a, soup):
    l2 = outlet_id(a, "L2")
    before = (count(a, PriceVersion), count(a, PriceList))
    assert ask(a, soup, {"price_cents": 700}, {"location_id": l2, "price_cents": 790}, {"location_id": 999_999, "price_cents": 1}).status_code == 404
    assert ask(a, soup, {"price_cents": 700}, {"price_cents": 710}).status_code == 422
    assert ask(a, soup, {"price_cents": None}).status_code == 422
    assert ask(a, soup, {"follows_base": True}).status_code == 422
    assert (count(a, PriceVersion), count(a, PriceList)) == before
    with a.c.app.state.session_factory() as s:
        assert s.get(Location, l2).price_list_id is None


def test_a_proposal_is_replaced_by_its_maker_and_never_by_another(a, soup):
    first = ask(a, soup, {"price_cents": 700}).json()[0]["id"]
    assert ask(a, soup, {"price_cents": 710}, who=JAAN).status_code == 409
    assert ask(a, soup, {"price_cents": 705}).status_code == 201
    later = (a.c.app.state.settings.clock() + timedelta(days=30)).isoformat()
    assert ask(a, soup, {"price_cents": 800}, valid_from=later).status_code == 201                          # next month is another decision
    waiting = mgr(a, JAAN).get("/api/v1/pricing/prices/pending").json()
    assert sorted(v["price_cents"] for v in waiting) == [705, 800] and first not in [v["id"] for v in waiting]


def test_a_place_that_got_a_list_meanwhile_and_other_companies(a, b, soup):
    l2 = outlet_id(a, "L2")
    assert ask(a, soup, {"location_id": l2, "price_cents": 790}).status_code == 201
    assert ask(a, soup, {"location_id": l2, "price_cents": 800}).status_code == 409                         # the page is old
    pl = row(a, soup, "Kohvik A sadam")["price_list_id"]
    theirs = mgr(b, MARI)
    assert theirs.post(f"/api/v1/pricing/products/{soup}/prices", {"prices": [{"price_cents": 1}]}).status_code == 404
    assert theirs.post(f"/api/v1/pricing/outlets/{l2}/own-list", {}).status_code == 404
    pid = new_product(b, sku="OMA", name="Oma")["product"]["id"]
    for bad in ({"price_list_id": pl, "price_cents": 1}, {"location_id": l2, "price_cents": 1}):
        assert theirs.post(f"/api/v1/pricing/products/{pid}/prices", {"prices": [bad]}).status_code == 404
