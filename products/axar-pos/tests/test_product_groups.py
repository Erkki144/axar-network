"""Product groups as a tool (owner 28.12): many products to a group at once, the order of the groups, and the old
till headings that were only words on products.

Moving changes the group and nothing else: not the price, the VAT class, the station or a past sale.
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from axar_pos.models import AuthEvent, Product
from test_catalog_pricing import MARI, mgr, till
from test_group_defaults import group, listed, product, put

C = "/api/v1/catalog"


def post(a, path, body=None, expect=200, who=MARI):
    r = mgr(a, who).post(f"{C}{path}", body or {})
    assert r.status_code == expect, r.text
    return r.json()


def rows(a, **q):
    return {p["name"]: p for p in mgr(a, MARI).get(f"{C}/products?" + "&".join(f"{k}={v}" for k, v in q.items())).json()}


def events(app, name):
    with app.state.session_factory() as s:
        return [json.loads(d) for d in s.scalars(select(AuthEvent.detail).where(AuthEvent.event == name).order_by(AuthEvent.id))]


def test_many_products_move_at_once_and_only_their_group_changes(a, app):
    drinks = group(a, "Joogid", default_tax="reduced", default_station="bar")
    tea, juice, kept = product(a, "Teepott"), product(a, "Pirnimahl"), product(a, "Kruus", group_id=drinks["id"])
    ids = [juice["id"], tea["id"], tea["id"], kept["id"]]
    before = rows(a)
    look = post(a, "/products/regroup", {"product_ids": ids, "group_id": drinks["id"], "preview": True})
    assert {c["name"] for c in look["changes"]} == {"Teepott", "Pirnimahl"}                 # the third is there already
    assert rows(a) == before and events(app, "catalog.products_regrouped") == []              # nothing was written
    done = post(a, "/products/regroup", {"product_ids": ids, "group_id": drinks["id"]})
    assert done["changes"] == look["changes"]
    after = rows(a)
    for n in ("Teepott", "Pirnimahl"):
        differs = {k for k in after[n] if after[n][k] != before[n][k]}
        assert differs == {"group_id", "group", "version"}, differs                         # not the VAT, not the station
    assert after["Kruus"] == before["Kruus"]
    assert events(app, "catalog.products_regrouped") == [{"to": drinks["id"], "products": [
        {"product": i, "was": None} for i in sorted((tea["id"], juice["id"]))]}]
    # a card opened before the move is not saved over it
    r = mgr(a, MARI).put(f"{C}/products/{tea['id']}", {"version": before["Teepott"]["version"], "name": "Tee"})
    assert r.status_code == 409
    post(a, "/products/regroup", {"product_ids": [tea["id"]], "group_id": None})
    assert rows(a)["Teepott"]["group"] is None


def test_the_move_is_refused_whole(a):
    gone = group(a, "Vana")
    put(a, gone, active=False)
    tea = product(a, "Teepott")
    before = rows(a)
    post(a, "/products/regroup", {"product_ids": [tea["id"]], "group_id": gone["id"]}, expect=422)
    fine = group(a, "Uus")
    post(a, "/products/regroup", {"product_ids": [tea["id"], 999_999], "group_id": fine["id"]}, expect=404)
    post(a, "/products/regroup", {"product_ids": [], "group_id": fine["id"]}, expect=422)
    assert rows(a) == before


def test_a_group_lists_what_is_under_it_and_the_rest_are_in_no_group(a):
    drinks = group(a, "Joogid")
    hot = group(a, "Kuumad", parent_id=drinks["id"])
    product(a, "Kakao", group_id=hot["id"])
    product(a, "Teepott")
    assert set(rows(a, group_id=drinks["id"])) == {"Kakao"}
    assert "Teepott" in rows(a, ungrouped="true") and "Kakao" not in rows(a, ungrouped="true")


def test_the_order_of_the_groups_is_the_order_at_the_till(a, app):
    ids = {n: group(a, n)["id"] for n in ("Aasia", "Burgerid", "Supid")}
    on_sale = [p["id"] for p in till(a).values()][:3]
    for gid, pid in zip(ids.values(), on_sale, strict=True):
        post(a, "/products/regroup", {"product_ids": [pid], "group_id": gid})
    want = [ids["Supid"], ids["Aasia"], ids["Burgerid"]]
    out = post(a, "/groups/order", {"ids": want})
    assert [g["id"] for g in out] == want
    assert events(app, "catalog.groups_ordered") == [{"parent": None, "was": list(ids.values()), "now": want}]
    post(a, "/groups/order", {"ids": want})
    assert len(events(app, "catalog.groups_ordered")) == 1                                    # nothing changed: nothing said
    shown = sorted((p for p in till(a).values() if p["category_place"] is not None), key=lambda p: p["category_place"])
    assert [p["category"] for p in shown] == ["Supid", "Aasia", "Burgerid"]
    # a group made later comes last, it does not jump to the front
    late = group(a, "Aaa hiline")
    assert [g["name"] for g in mgr(a, MARI).get(f"{C}/groups").json()][-1] == late["name"]


@pytest.mark.parametrize("wrong", ["one missing", "one twice", "one of another branch"])
def test_an_order_made_from_an_old_list_is_refused(a, wrong):
    x, y = group(a, "Aasia")["id"], group(a, "Burgerid")["id"]
    below = group(a, "Vürtsine", parent_id=x)["id"]
    ids = {"one missing": [y], "one twice": [y, x, x], "one of another branch": [y, x, below]}[wrong]
    post(a, "/groups/order", {"ids": ids}, expect=409)
    assert {g["sort"] for g in listed(a).values()} == {0}


def test_old_till_headings_become_groups_and_the_till_shows_the_same(a, app):
    def sold():
        return {p["name"]: p["category"] for p in till(a).values()}
    with app.state.session_factory() as s:                                                     # as an older version left them
        for p, word in zip(s.scalars(select(Product).where(Product.tenant_id == "t-a").order_by(Product.id)),
                           ("Kohv", "Kohv", "Toit"), strict=False):
            p.category = word
        s.commit()
    seen = sold()
    words = {h["name"]: h["product_count"] for h in mgr(a, MARI).get(f"{C}/old-headings").json()}
    assert words and "Muud" not in words and listed(a) == {}
    have = group(a, sorted(words)[0].upper())                                               # one was made by hand already
    made = post(a, "/old-headings/adopt")
    assert {g["name"].lower() for g in made} == {w.lower() for w in words}
    assert {n: g["product_count"] for n, g in listed(a).items() if n in words} == {n: c for n, c in words.items() if n.upper() != have["name"]}
    assert len(listed(a)) == len(words)
    assert {n: c.lower() for n, c in sold().items()} == {n: c.lower() for n, c in seen.items()}
    assert mgr(a, MARI).get(f"{C}/old-headings").json() == [] and post(a, "/old-headings/adopt") == []
    assert len(events(app, "catalog.headings_adopted")) == 1


def test_another_company_moves_and_orders_nothing(a, b):
    mine, tea = group(a, "Joogid")["id"], product(a, "Teepott")["id"]
    other = b.as_role("manager")
    assert other.post(f"{C}/products/regroup", {"product_ids": [tea], "group_id": None}).status_code == 404
    assert other.post(f"{C}/groups/order", {"ids": [mine]}).status_code == 409
    theirs = other.post(f"{C}/groups", {"name": "B-ryhm"}).json()["id"]
    assert mgr(a, MARI).post(f"{C}/products/regroup", {"product_ids": [tea], "group_id": theirs}).status_code == 404
    assert rows(a)["Teepott"]["group_id"] is None
