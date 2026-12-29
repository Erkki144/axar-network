"""The office's one search box (owner 27.12): what it finds, in which order and for whom.

Who may ask: tests/test_auth.py. Runs on SQLite and PostgreSQL."""

from __future__ import annotations

import pytest

from axar_pos import office_search
from axar_pos.models import Item, ItemPack, Location, Product, ProductBarcode, Register, Staff
from conftest import Api

URL = "/api/v1/admin/search"


def find(api, q):
    r = api.get(URL, params={"q": q})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def filled(app, a, clock):
    with app.state.session_factory.begin() as s:
        def product(sku, name, tenant="t-a", active=True):
            p = Product(tenant_id=tenant, sku=sku, name=name, price_cents=100, active=active)
            s.add(p)
            s.flush()
            return p

        product("P-1", "Suur Limonaad")
        lemon = product("P-2", "Limonaad")
        product("P-3", "Limonaad vana", active=False)
        product("LIMO", "Zzz jook")
        product("P-5", "100% mahl")
        s.add(ProductBarcode(tenant_id="t-a", product_id=lemon.id, code="4740001"))
        item = Item(tenant_id="t-a", sku="K-1", name="Limonaadi siirup", kind="ingredient", uom="l")
        s.add(item)
        s.flush()
        s.add(ItemPack(tenant_id="t-a", item_id=item.id, name="kanister", qty_micro=5_000_000, barcode="4740002",
                       created_by="test", created_at=clock()))
        two = Location(tenant_id="t-a", code="L2", name="Limonaadikohvik")
        s.add(two)
        s.flush()
        s.add(Register(tenant_id="t-a", location_id=two.id, code="R9", name="Limo kassa"))
        s.add(Staff(id="s-1", tenant_id="t-a", display_name="Limar Tamm", active=True, created_at=clock()))
    return two.id


def test_one_question_finds_every_kind_and_the_closest_comes_first(a, filled):
    d = find(a, "  LIMO ")
    assert [p["name"] for p in d["products"]] == ["Zzz jook", "Limonaad", "Suur Limonaad", "Limonaad vana"]
    assert [p["active"] for p in d["products"]][-1] is False                # what is not sold any more stands last
    assert [i["name"] for i in d["items"]] == ["Limonaadi siirup"]
    assert [x["name"] for x in d["people"]] == []                           # "Lima" is not "limo"
    assert [x["name"] for x in d["places"]] == ["Limonaadikohvik"]
    assert [(x["name"], x["place"]) for x in d["registers"]] == [("Limo kassa", "Limonaadikohvik")]
    assert [x["name"] for x in find(a, "lima")["people"]] == ["Limar Tamm"]


def test_a_scanned_barcode_finds_its_product_or_its_goods(a, filled):
    assert [p["name"] for p in find(a, "4740001")["products"]] == ["Limonaad"]
    assert [i["name"] for i in find(a, "4740002")["items"]] == ["Limonaadi siirup"]
    assert find(a, "474000")["products"] == []                              # a code is the whole code


def test_signs_are_signs_and_one_letter_asks_nothing(a, filled):
    assert [p["name"] for p in find(a, "0%")["products"]] == ["100% mahl"]
    assert find(a, "__")["products"] == []
    assert not any(find(a, "l").values()) and not any(find(a, "   ").values())
    assert a.get(URL).status_code == 422 and a.get(URL, params={"q": "x" * 101}).status_code == 422


def test_a_few_of_each_and_nothing_of_another_company(app, a, filled):
    with app.state.session_factory.begin() as s:
        for n in range(20):
            s.add(Item(tenant_id="t-a", sku=f"M-{n}", name=f"Mahl {n:02d}", kind="resale", uom="pcs"))
    assert [i["name"] for i in find(a, "mahl")["items"]] == [f"Mahl {n:02d}" for n in range(office_search.EACH)]
    other = Api(a.c, "t-b", "bert")
    assert not any(find(other, "limo").values()) and not any(find(other, "4740001").values())


def test_a_place_manager_finds_only_their_places_and_no_people(app, a, filled):
    with app.state.session_factory() as s:
        own = office_search.search(s, "t-a", "limo", {filled + 1000})
        there = office_search.search(s, "t-a", "limo", {filled})
        people = office_search.search(s, "t-a", "lima", {filled})["people"]
    assert own["places"] == own["registers"] == people == []
    assert len(there["places"]) == len(there["registers"]) == 1
    assert own["products"]                                                  # the menu is the same everywhere
