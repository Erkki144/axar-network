"""A new product takes its VAT class and its station from its group (owner 25.12). An existing one never
changes because a group did. Runs on SQLite and PostgreSQL."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from axar_pos.models import AuthEvent, Item, Product
from test_catalog_import import HEAD, load, preview
from test_catalog_pricing import MARI, mgr, till  # noqa: F401


def group(a, name, expect=201, **kw):
    r = mgr(a, MARI).post("/api/v1/catalog/groups", {"name": name, **kw})
    assert r.status_code == expect, r.text
    return r.json()


def put(a, g, expect=200, **kw):
    body = {k: g[k] for k in ("name", "parent_id", "sort", "active")} | kw
    r = mgr(a, MARI).put(f"/api/v1/catalog/groups/{g['id']}", body)
    assert r.status_code == expect, r.text
    return r.json()


def product(a, name, expect=201, **kw):
    r = mgr(a, MARI).post("/api/v1/catalog/products", {"name": name, "base_price_cents": 300, **kw})
    assert r.status_code == expect, r.text
    return r.json()["product"] if expect == 201 else r.json()


def listed(a):
    return {g["name"]: g for g in mgr(a, MARI).get("/api/v1/catalog/groups").json()}


def card(a, pid):
    return mgr(a, MARI).get(f"/api/v1/catalog/products/{pid}").json()


@pytest.fixture
def drinks(a):
    """Joogid (reduced, bar) > Kuumad (says nothing) > Tee (kitchen); Raamatud (says nothing at all)."""
    top = group(a, "Joogid", default_tax="reduced", default_station="bar")
    hot = group(a, "Kuumad", parent_id=top["id"])
    tea = group(a, "Tee", parent_id=hot["id"], default_station="kitchen")
    return {"Joogid": top, "Kuumad": hot, "Tee": tea, "Raamatud": group(a, "Raamatud")}


@pytest.mark.parametrize("where, tax, station", [
    ("Joogid", "reduced", "bar"), ("Kuumad", "reduced", "bar"), ("Tee", "reduced", "kitchen"),
    ("Raamatud", "standard", "kitchen"), (None, "standard", "kitchen")])
def test_a_new_product_takes_each_value_from_the_nearest_group_that_says_it(a, drinks, where, tax, station):
    gid = drinks[where]["id"] if where else None
    p = product(a, "Uus", group_id=gid)
    assert (p["tax_category"], p["prep_station"]) == (tax, station)
    if where:       # what the office shows beside the group is what the server gives
        shown = listed(a)[where]["for_new"]
        assert (shown["tax"] or "standard", shown["station"] or "kitchen") == (tax, station)


def test_what_the_person_says_wins_over_the_group(a, drinks):
    p = product(a, "Kohviuba", group_id=drinks["Joogid"]["id"], tax_category="standard", prep_station="none")
    assert (p["tax_category"], p["prep_station"]) == ("standard", "none")
    p = product(a, "Vein", group_id=drinks["Joogid"]["id"], tax_category="standard")      # one said, one from the group
    assert (p["tax_category"], p["prep_station"]) == ("standard", "bar")


def test_changing_or_moving_a_group_changes_no_product(app, a, drinks):
    before = product(a, "Espresso", group_id=drinks["Kuumad"]["id"])
    put(a, drinks["Joogid"], default_tax="zero", default_station="none")
    put(a, drinks["Kuumad"], parent_id=drinks["Raamatud"]["id"])
    assert card(a, before["id"]) == before                                   # the version too
    after = product(a, "Filter", group_id=drinks["Kuumad"]["id"])
    assert (after["tax_category"], after["prep_station"]) == ("standard", "kitchen")
    moved = mgr(a, MARI).put(f"/api/v1/catalog/products/{before['id']}",
                             {"version": before["version"], "group_id": drinks["Joogid"]["id"]}).json()
    assert (moved["tax_category"], moved["prep_station"]) == ("reduced", "bar")     # its own values stay
    with app.state.session_factory() as s:
        saved = [json.loads(d) for d in s.scalars(select(AuthEvent.detail).where(
            AuthEvent.event == "catalog.group_saved").order_by(AuthEvent.id))]
    assert saved[-2]["was"]["default_tax"] == "reduced" and saved[-2]["now"]["default_tax"] == "zero"


def test_a_caller_that_does_not_know_the_defaults_leaves_them_alone_and_null_clears_them(a, drinks):
    g = put(a, drinks["Joogid"], name="Jook")
    assert (g["default_tax"], g["default_station"]) == ("reduced", "bar")
    g = put(a, g, default_tax=None)
    assert (g["default_tax"], g["default_station"]) == (None, "bar")
    assert put(a, g, expect=422, default_tax="24")


def test_two_groups_with_one_name_are_not_made_in_one_place(a, drinks):
    assert "already a group" in group(a, "joogid", expect=409)["message"]
    group(a, "Tee", parent_id=drinks["Joogid"]["id"])                        # elsewhere in the tree it is fine
    put(a, drinks["Kuumad"], name="TEE", expect=409)
    put(a, drinks["Joogid"], default_tax="zero")                             # itself is not its own twin


def test_a_number_is_given_when_the_person_gives_none(app, a):
    with app.state.session_factory() as s:                                    # goods share the numbers of products
        s.add(Item(tenant_id="t-a", sku="2041", name="Riis", kind="ingredient", uom="kg"))
        s.commit()
    product(a, "Kood ribalt", sku="4740012345678")                           # a barcode as a number does not count
    assert [product(a, n)["sku"] for n in ("Üks", "Kaks")] == ["2042", "2043"]
    assert product(a, "Kolm", sku="mahl")["sku"] == "MAHL"
    assert product(a, "Neli")["sku"] == "2044"


def test_the_same_new_product_sent_twice_is_one_product(app, a):
    product(a, "Limonaad")
    assert "1001" in product(a, " Limonaad ", expect=409)["message"]
    product(a, "Limonaad", sku="LIMO2")                                      # meant: the person gave the number
    with app.state.session_factory() as s:
        assert len(s.scalars(select(Product.id).where(Product.name == "Limonaad")).all()) == 2


def test_two_people_adding_at_once_get_two_numbers(a):
    names = [f"Toode {i}" for i in range(6)]
    with ThreadPoolExecutor(6) as pool:
        got = list(pool.map(lambda n: product(a, n)["sku"], names))
    assert sorted(got) == [str(1001 + i) for i in range(6)]


def test_a_file_follows_the_same_groups_and_says_so(a, drinks):
    text = HEAD + ("TEE1;Must tee;2,00;Joogid > Kuumad > Tee;;;\n"
                   "MAHL;Mahl;3,00;Joogid > Külmad;;;\n"                      # a group the file adds under Joogid
                   "VIIN;Vein;5,00;Joogid;Tavamäär;Ei kuhugi;\n")
    rows = preview(a, text)["rows"]
    assert [r["errors"] for r in rows] == [[], [], []]
    assert rows[0]["notes"] == ["käibemaks „Vähendatud määr“ rühmalt Joogid", "valmistatakse „Köök“ rühmalt Joogid > Kuumad > Tee"]
    assert rows[2]["notes"] == []
    load(a, text)
    got = {p["sku"]: (p["tax_category"], p["prep_station"]) for p in mgr(a, MARI).get("/api/v1/catalog/products").json()}
    assert (got["TEE1"], got["MAHL"], got["VIIN"]) == (("reduced", "kitchen"), ("reduced", "bar"), ("standard", "none"))
    assert mgr(a, MARI).post("/api/v1/catalog/products", {"name": "Kali", "base_price_cents": 200,
                             "group_id": listed(a)["Külmad"]["id"]}).json()["product"]["tax_category"] == "reduced"


def test_a_file_without_a_vat_class_is_refused_when_no_group_gives_one(a, drinks):
    row = preview(a, HEAD + "RAAM;Raamat;9,00;Raamatud;;;\n")["rows"][0]
    assert row["errors"] == ["uuel tootel puudub käibemaks"]


def test_a_group_changed_after_the_look_stops_the_file(a, drinks):
    text = HEAD + "MAHL;Mahl;3,00;Joogid;;;\n"
    seen = preview(a, text)["hash"]
    put(a, drinks["Joogid"], default_tax="zero")
    load(a, text, expect=409, seen=seen)


def test_the_forms_get_todays_rates(a):
    assert mgr(a, MARI).get("/api/v1/catalog/tax-rates").json() == {"standard": 2400, "reduced": 900, "zero": 0}


def test_the_same_product_or_group_added_twice_at_once_is_made_once(a):
    def codes(path, body):
        with ThreadPoolExecutor(6) as pool:
            return sorted(r.status_code for r in pool.map(lambda _: mgr(a, MARI).post(path, body), range(6)))

    assert codes("/api/v1/catalog/products", {"name": "Sama", "base_price_cents": 100}) == [201] + [409] * 5
    assert codes("/api/v1/catalog/groups", {"name": "Sama"}) == [201] + [409] * 5
