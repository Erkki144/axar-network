"""Price labels (T12): a label says the price the till asks, and never that food is free of an allergen nobody has checked.

Who and how, written down before the code:
- The manager prints the labels of the place and after a price change only the ones that changed.
- Two places with two prices get two labels (who prints for which: test_price_labels_rights.py).
- A price that starts tomorrow is printed today, for tomorrow.
"""

from __future__ import annotations

from datetime import timedelta

from test_allergens import ok
from test_catalog_pricing import JAAN, MARI, approve, mgr, outlet_id, propose, till, two_outlets  # noqa: F401
from test_place_prices import accept, ask, soup  # noqa: F401
from test_time_prices import on_sale

URL = "/api/v1/pricing/labels"


def page(a, place="L1", **q):
    r = mgr(a, MARI).get(URL + f"?location_id={outlet_id(a, place)}" + "".join(f"&{x}={v}" for x, v in q.items()))
    return ok(r)


def label(a, sku="SELJ", place="L1", **q):
    return next((x for x in page(a, place, **q)["labels"] if x["sku"] == sku), None)


def same_as_till(a, place, register):
    """The same number in two places: every label says what the till asks."""
    told = {x["sku"]: x["price_cents"] for x in page(a, place)["labels"]}
    sold = {s: p["price_cents"] for s, p in till(a, register).items() if not (p["open_price"] or p["extra"] or p["variants"])}
    assert told == sold and told
    return told


def test_each_place_prints_the_price_of_its_own_till(a, soup):  # noqa: F811
    accept(a, ask(a, soup, {"location_id": outlet_id(a, "L2"), "price_cents": 790}))
    assert same_as_till(a, "L1", "R1")["SELJ"] == 650 and same_as_till(a, "L2", "R3")["SELJ"] == 790
    accept(a, ask(a, soup, {"price_list_id": mgr(a, MARI).get("/api/v1/pricing/lists").json()[0]["id"], "price_cents": None}))
    assert "SELJ" not in same_as_till(a, "L2", "R3") and same_as_till(a, "L1", "R1")["SELJ"] == 650


def test_only_what_is_new_or_changed_in_a_week_is_marked(a, soup):  # noqa: F811
    clock = a.c.app.state.settings.clock
    assert label(a)["changed"] and label(a)["was_cents"] is None                    # on sale since today
    assert not label(a, "KOHV")["changed"]                                          # an old price
    clock.at += timedelta(days=8)
    assert not label(a)["changed"]
    accept(a, ask(a, soup, {"price_cents": 700}))
    assert (label(a)["changed"], label(a)["was_cents"], label(a)["price_cents"]) == (True, 650, 700)


def test_a_coming_price_is_told_today_and_printed_for_its_day(a, soup):  # noqa: F811
    clock = a.c.app.state.settings.clock
    start = clock.at + timedelta(days=2)
    v = propose(a, soup, 720, valid_from=start.isoformat())
    assert label(a)["next"] is None                                                 # proposed is not decided
    assert approve(a, v["id"]).status_code == 200
    now = label(a)
    assert now["price_cents"] == 650 and now["next"]["price_cents"] == 720
    day = (start + timedelta(days=1)).date().isoformat()
    then = label(a, day=day)
    assert (then["price_cents"], then["changed"], then["next"]) == (720, True, None)
    assert label(a, day=start.date().isoformat())["price_cents"] == 650             # that morning the old one still holds
    for wrong in (clock.at - timedelta(days=1), clock.at + timedelta(days=400)):
        r = mgr(a, MARI).get(f"{URL}?day={wrong.date().isoformat()}")
        assert r.status_code == 422 and "coming day" in r.json()["message"]


def test_a_time_price_is_told_but_the_label_says_the_usual_one(a, app, clock):
    a.app = app
    on_sale(a, frm=0, to=1439)
    assert till(a)["KOHV"]["price_cents"] == 190
    assert (label(a, "KOHV")["price_cents"], label(a, "KOHV")["timed"]) == (250, True)


def test_extras_choices_and_what_the_till_hides_have_no_label(a, soup):  # noqa: F811
    boss = mgr(a, MARI)
    made = ok(boss.post(f"/api/v1/catalog/products/{soup}/variants", {"label": "suur", "base_price_cents": 800}))
    accept_all(a)
    told = {x["name"]: x["price_cents"] for x in page(a)["labels"]}
    assert "Seljanka" not in told and 800 in told.values(), made
    extra = ok(boss.post(f"/api/v1/catalog/products/{a.product_id('KOHV')}/extras", {"name": "Hapukoor", "price_cents": 50}))
    accept_all(a)
    assert extra and not any("Hapukoor" in x["name"] for x in page(a)["labels"])
    same_as_till(a, "L1", "R1")


def accept_all(a):
    for v in mgr(a, JAAN).get("/api/v1/pricing/prices/pending").json():
        assert approve(a, v["id"]).status_code == 200
