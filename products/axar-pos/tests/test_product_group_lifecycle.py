"""G2: a product classification is a stable tree, not a way to lose products."""
from test_group_defaults import group, put, product, card  # noqa: F401
from test_catalog_pricing import MARI, mgr


def test_product_group_cannot_archive_a_parent_with_active_children(a):
    parent = group(a, "Joogid")
    child = group(a, "Kuumad", parent_id=parent["id"])
    put(a, parent, expect=409, active=False)
    assert card(a, a.product_id("KOHV"))["id"] == a.product_id("KOHV")
    put(a, child, active=False)
    put(a, parent, active=False)
    group(a, "Uus", parent_id=parent["id"], expect=422)
    put(a, child, expect=422, active=True)
    put(a, parent, active=True)
    put(a, child, active=True)


def test_archived_product_group_cannot_receive_new_or_reactivated_products(a):
    g = group(a, "Arhiiv")
    p = product(a, "Vana", group_id=g["id"])
    m = mgr(a, MARI)
    assert m.put(f"/api/v1/catalog/products/{p['id']}", {"version": p["version"], "active": False}).status_code == 200
    put(a, g, active=False)
    product(a, "Uus", expect=422, group_id=g["id"])
    archived = card(a, p["id"])
    assert m.put(f"/api/v1/catalog/products/{p['id']}", {"version": archived["version"], "active": True}).status_code == 422
    other = product(a, "Teine")
    assert m.put(f"/api/v1/catalog/products/{other['id']}", {"version": other["version"], "group_id": g["id"]}).status_code == 422
    assert card(a, p["id"]) == archived
    assert card(a, other["id"])["group_id"] is None


def test_parallel_group_archive_and_product_creation_cannot_both_succeed(a):
    from concurrent.futures import ThreadPoolExecutor
    g = group(a, "Konkureeriv")
    m = mgr(a, MARI)
    with ThreadPoolExecutor(2) as pool:
        create = pool.submit(m.post, "/api/v1/catalog/products",
                             {"name": "Uus", "base_price_cents": 300, "group_id": g["id"]})
        archive = pool.submit(m.put, f"/api/v1/catalog/groups/{g['id']}",
                              {"name": g["name"], "active": False})
        assert (create.result().status_code, archive.result().status_code) in ((201, 409), (422, 200))
    actual = next(x for x in m.get("/api/v1/catalog/groups").json() if x["id"] == g["id"])
    assert actual["active"] or actual["product_count"] == 0
