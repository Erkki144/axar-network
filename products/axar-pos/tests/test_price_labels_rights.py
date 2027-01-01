"""Price labels (T12): what a label says of allergens, and who prints for which place. With real sign-in."""

from __future__ import annotations

from test_allergens import k, mark, ok, recipe  # noqa: F401  (fixture)
from test_auth import settings, shop, world  # noqa: F401  (fixtures)
from test_office_places import manager_office

URL = "/api/v1/pricing/labels"


def coffee(c):
    return next(x for x in ok(c.get(URL))["labels"] if x["sku"] == "KOHV")


def test_allergens_are_known_only_when_every_part_is_checked(k):  # noqa: F811
    a = k["a"]
    assert (coffee(a)["contains"], coffee(a)["allergens_known"]) == ([], False)     # no recipe: nobody knows
    recipe(a, [k["flour"], k["salt"]], product_id=k["product"])
    ok(mark(a, k["flour"], ["gluten"]))
    assert (coffee(a)["contains"], coffee(a)["allergens_known"]) == (["gluten"], False)
    ok(mark(a, k["salt"], []))
    assert (coffee(a)["contains"], coffee(a)["allergens_known"]) == (["gluten"], True)


def test_a_place_manager_prints_for_the_own_place_only(shop, world):  # noqa: F811
    boss = manager_office(shop, world, shop["manager"])                             # of L1
    l1, l2 = world.ids[("t-a", "L1")], world.ids[("t-a", "L2")]
    got = ok(boss.get(URL))
    assert got["location_id"] == l1 and [x["id"] for x in got["places"]] == [l1]
    assert boss.get(f"{URL}?location_id={l2}").status_code == 403
    assert {x["id"] for x in ok(shop["adm"].get(URL))["places"]} == {l1, l2}
    assert shop["adm"].get(f"{URL}?location_id={world.ids[('t-b', 'L1')]}").status_code == 404
    assert shop["till"].get(URL).status_code in (401, 403)
