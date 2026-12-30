"""0109: a product group says which course its food waits for at a table, so the waiter presses nothing for it."""
import pytest
from test_catalog_pricing import till as menu
from test_group_defaults import group, listed, put
from test_product_groups import post

from axar_pos import catalog
from axar_pos.models import ProductGroup


def courses(a):
    return {sku: p["course"] for sku, p in menu(a).items()}


def test_the_nearest_group_that_says_it_decides(a):
    food = group(a, "Köök", course=2)
    sweet = group(a, "Magustoit", parent_id=food["id"], course=3)
    soup = group(a, "Supid", parent_id=food["id"], course=1)
    ids = {n: a.product_id(n) for n in list(menu(a))[:3]}
    main, cake, borsch = ids
    for sku, g in ((main, food), (cake, sweet), (borsch, soup)):
        post(a, "/products/regroup", {"product_ids": [ids[sku]], "group_id": g["id"]})
    assert {n: courses(a)[n] for n in ids} == {main: 2, cake: 3, borsch: None}       # at once is said by saying nothing
    put(a, sweet, course=None)                                                          # now as the group above, at once and everywhere
    assert courses(a)[cake] == 2
    put(a, food)                                                                        # an older office leaves it out: it stays
    assert listed(a)["Köök"]["course"] == 2
    put(a, food, course=None)
    assert {n: courses(a)[n] for n in ids} == {main: None, cake: None, borsch: None}


@pytest.mark.parametrize("bad", [0, 5, "2", 1.5, True])
def test_only_a_course_that_exists(a, bad):
    group(a, "Köök", expect=422, course=bad)


def test_a_damaged_tree_ends(a, app):
    one, two = group(a, "Üks", course=2), group(a, "Kaks")
    with app.state.session_factory.begin() as s:
        s.get(ProductGroup, two["id"]).parent_id = two["id"]
        s.flush()
        assert catalog.group_courses(s, s.get(ProductGroup, one["id"]).tenant_id) == {one["id"]: 2}
