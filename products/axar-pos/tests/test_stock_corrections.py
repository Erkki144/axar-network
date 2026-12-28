"""Goods and suppliers that exist can be corrected, and an old purchase paper can be found (roadmap row 9).

A correction changes what goods are called, never what was booked: stock, value and old papers stay.
SQLite and PostgreSQL (AXAR_TEST_PG)."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from axar_pos import inventory
from axar_pos.models import AuthEvent, Item, StockMovement, SupplierDocument
from test_inventory import KG, deliver, inv, stock_of  # noqa: F401  (inv is a fixture)
from test_receiving_match import match, rv  # noqa: F401  (rv is a fixture)

FIELDS = ("sku", "name", "kind", "group_id")


def item(m, item_id):
    return next(x for x in m.get("/api/v1/inventory/items").json() if x["id"] == item_id)


def save(m, item_id, was=None, **new):
    seen = {f: (was or item(m, item_id))[f] for f in FIELDS}
    return m.put(f"/api/v1/inventory/items/{item_id}", {**seen, **new, "was": seen})


def add(m, name, uom="kg", kind="ingredient", **kw):
    r = m.post("/api/v1/inventory/items", {"name": name, "kind": kind, "uom": uom, **kw})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def supplier(m, supplier_id):
    x = next(x for x in m.get("/api/v1/inventory/suppliers").json() if x["id"] == supplier_id)
    return {"code": x["code"], "name": x["name"]}


def save_supplier(m, supplier_id, was=None, **new):
    seen = was or supplier(m, supplier_id)
    return m.put(f"/api/v1/inventory/suppliers/{supplier_id}", {**seen, **new, "was": seen})


def audit(inv, event):  # noqa: F811
    with inv["app"].state.session_factory() as s:
        return [json.loads(e.detail) for e in s.scalars(select(AuthEvent).where(AuthEvent.event == event).order_by(AuthEvent.id))]


def test_goods_are_corrected_and_nothing_booked_changes(inv):  # noqa: F811
    m, pot = inv["m"], inv["potato"]
    deliver(inv, "SL-1")
    other = add(m, "Sool")
    group = m.post("/api/v1/inventory/item-groups", {"name": "Juurviljad", "parent_id": None}).json()["id"]

    def booked():
        with inv["app"].state.session_factory() as s:
            return [(x.id, x.item_id, x.qty_micro, x.value_cents) for x in s.scalars(select(StockMovement).order_by(StockMovement.id))]
    before, stock = booked(), stock_of(inv, pot)
    r = save(m, pot, name="  Kartul, pestud ", sku="K-1", kind="resale", group_id=group)
    assert r.status_code == 200, r.text
    assert item(m, pot) == r.json() == {"id": pot, "sku": "K-1", "name": "Kartul, pestud", "kind": "resale", "uom": "kg",
                                        "group_id": group, "active": True}
    assert item(m, other)["name"] == "Sool"
    now = stock_of(inv, pot)
    assert booked() == before and all(now[k] == stock[k] for k in stock if k not in ("name", "sku", "kind", "group_id", "group"))
    assert audit(inv, "stock.item_changed") == [
        {"item": pot, "field": "sku", "was": "POTATO", "now": "K-1"},
        {"item": pot, "field": "name", "was": "Kartul", "now": "Kartul, pestud"},
        {"item": pot, "field": "kind", "was": "ingredient", "now": "resale"},
        {"item": pot, "field": "group_id", "was": None, "now": group}]


def test_the_unit_cannot_be_changed(inv):  # noqa: F811
    m, pot = inv["m"], inv["potato"]
    was = {f: item(m, pot)[f] for f in FIELDS}
    assert m.put(f"/api/v1/inventory/items/{pot}", {**was, "uom": "l", "was": was}).status_code == 422
    assert item(m, pot)["uom"] == "kg"


@pytest.mark.parametrize("new, code, words", [
    ({"name": "sool "}, 409, "goods with this name exist already: S-2"),
    ({"sku": "s-2"}, 409, "an item with this SKU exists"),
    ({"name": "   "}, 422, "the item needs a name"),
    ({"sku": "  "}, 422, "the item needs a number"),
    ({"name": "x" * 201}, 422, ""), ({"sku": "x" * 65}, 422, ""), ({"kind": "gold"}, 422, ""),
    ({"group_id": 99999}, 404, "item group not found"),
])
def test_a_wrong_correction_is_refused_and_writes_nothing(inv, new, code, words):  # noqa: F811
    m, pot = inv["m"], inv["potato"]
    add(m, "Sool", sku="S-2")
    was = item(m, pot)
    r = save(m, pot, **new)
    assert r.status_code == code and words in r.text, r.text
    assert item(m, pot) == was and audit(inv, "stock.item_changed") == []


def test_an_archived_group_takes_no_new_goods_but_keeps_its_own(inv):  # noqa: F811
    m, pot = inv["m"], inv["potato"]
    g = m.post("/api/v1/inventory/item-groups", {"name": "Vana", "parent_id": None}).json()
    with inv["app"].state.session_factory() as s:
        from axar_pos.models import ItemGroup
        s.get(Item, pot).group_id = g["id"]
        s.get(ItemGroup, g["id"]).active = False
        s.commit()
    salt = add(m, "Sool")
    r = save(m, salt, group_id=g["id"])
    assert r.status_code == 422 and "archived" in r.text
    assert save(m, pot, name="Kartul 2").status_code == 200          # its own group is not a new choice


def test_what_somebody_changed_meanwhile_is_not_overwritten(inv):  # noqa: F811
    m, pot, sup = inv["m"], inv["potato"], inv["sup"]
    seen, seen_sup = item(m, pot), supplier(m, sup)
    assert save(m, pot, was=seen, kind="packaging").status_code == 200
    r = save(m, pot, was=seen, name="Kartul B")
    assert r.status_code == 409 and "somebody changed this meanwhile" in r.text
    assert (item(m, pot)["name"], item(m, pot)["kind"]) == ("Kartul", "packaging")
    assert save_supplier(m, sup, was=seen_sup, name="Talu AS").status_code == 200
    assert save_supplier(m, sup, was=seen_sup, name="Talu Ltd").status_code == 409
    assert supplier(m, sup)["name"] == "Talu AS"


def test_the_same_save_sent_twice_is_one_change(inv):  # noqa: F811
    m, pot, sup = inv["m"], inv["potato"], inv["sup"]
    seen, seen_sup = item(m, pot), supplier(m, sup)
    assert [save(m, pot, was=seen, name="Muna").status_code for _ in range(2)] == [200, 200]
    assert [save_supplier(m, sup, was=seen_sup, name="Kana OÜ").status_code for _ in range(2)] == [200, 200]
    assert len(audit(inv, "stock.item_changed")) == 1 == len(audit(inv, "stock.supplier_changed"))


def test_the_longest_names_fit_the_audit(inv):  # noqa: F811
    m, pot = inv["m"], inv["potato"]
    assert save(m, pot, name="õ" * 200).status_code == 200
    assert save(m, pot, name="ä" * 200).status_code == 200
    assert [d["now"][0] for d in audit(inv, "stock.item_changed")] == ["õ", "ä"]


def test_goods_sold_directly_stay_sellable_and_a_batch_product_is_no_bought_goods(inv):  # noqa: F811
    m = inv["m"]
    bottle, soup = add(m, "Vesi", "pcs", "resale"), add(m, "Supipõhi", "l", "finished")
    assert m.post("/api/v1/inventory/sell-item", {"product_id": inv["supp"], "item_id": bottle}).status_code == 200
    r = save(m, bottle, kind="ingredient")
    assert r.status_code == 422 and "sold directly: Kartulisupp" in r.text
    assert save(m, bottle, kind="finished").status_code == 200
    assert m.post("/api/v1/inventory/recipes", {"output_item_id": soup, "valid_from": "2026-01-01", "yield_micro": KG,
                                                "lines": [{"item_id": inv["potato"], "qty_micro": KG}]}).status_code == 201
    r = save(m, soup, kind="resale")
    assert r.status_code == 422 and "batch recipe" in r.text
    assert item(m, soup)["kind"] == "finished"
    # no longer sold from stock: the kind is free again
    assert m.post("/api/v1/inventory/sell-item", {"product_id": inv["supp"], "item_id": None}).status_code == 200
    assert save(m, bottle, kind="ingredient").status_code == 200


def test_two_people_cannot_give_two_goods_or_suppliers_the_same_name(inv):  # noqa: F811
    m = inv["m"]
    ids = [add(m, f"Kaup {i}") for i in range(4)]
    with ThreadPoolExecutor(4) as pool:
        got = sorted(r.status_code for r in pool.map(lambda i: save(m, i, name="Sama nimi"), ids))
    assert got == [200, 409, 409, 409]
    with ThreadPoolExecutor(4) as pool:
        got = sorted(r.status_code for r in pool.map(
            lambda i: m.post("/api/v1/inventory/suppliers", {"code": f"C{i}", "name": "Uus OÜ"}), range(4)))
    assert got == [201, 409, 409, 409]


def test_a_supplier_is_corrected(inv):  # noqa: F811
    m, sup = inv["m"], inv["sup"]
    deliver(inv, "SL-1")
    two = m.post("/api/v1/inventory/suppliers", {"code": "MEIE", "name": "Meierei"}).json()["id"]
    assert save_supplier(m, sup, name=" Talu ja Pojad OÜ ", code="TALU").status_code == 200
    assert supplier(m, sup) == {"code": "TALU", "name": "Talu ja Pojad OÜ"} and supplier(m, two)["name"] == "Meierei"
    assert [d["supplier_id"] for d in m.get("/api/v1/inventory/documents").json()] == [sup]
    assert audit(inv, "stock.supplier_changed") == [
        {"supplier": sup, "field": "code", "was": "FARM", "now": "TALU"},
        {"supplier": sup, "field": "name", "was": "Talu OÜ", "now": "Talu ja Pojad OÜ"}]
    for new, words in (({"name": "MEIEREI"}, "a supplier with this name exists"), ({"code": "meie"}, "a supplier with this code exists")):
        r = save_supplier(m, sup, **new)
        assert r.status_code == 409 and words in r.text
    r = save_supplier(m, sup, name="  ")
    assert r.status_code == 422 and "needs a name and a code" in r.text


def test_another_company_cannot_correct_anything(inv, b):  # noqa: F811
    m, pot, sup = inv["m"], inv["potato"], inv["sup"]
    was, was_sup = item(m, pot), supplier(m, sup)
    other = b.as_role("manager")
    assert save(other, pot, was=was, name="Vargus").status_code == 404
    assert save_supplier(other, sup, was=was_sup, name="Vargus").status_code == 404
    assert item(m, pot) == was and supplier(m, sup) == was_sup


def test_receiving_knows_the_corrected_name_at_once(rv):  # noqa: F811
    """F100: the list of known names was told apart by the LENGTH of the names. A correction of the same
    length went unseen for a minute, and receiving offered the old name."""
    m = rv["m"]
    assert match(rv, {"name": "Kartul"})[0]["candidates"][0]["label"] == "Kartul"
    assert save(m, rv["potato"], name="Porgan").status_code == 200
    assert match(rv, {"name": "Porgan"})[0]["candidates"][0]["label"] == "Porgan"
    assert not [c for c in match(rv, {"name": "Kartul"})[0]["candidates"] if c["label"] == "Kartul"]
    # two goods swap their names: the same names, the same length, other goods
    a, b_ = rv["milk25"], rv["milk35"]
    x, y = item(m, a)["name"], item(m, b_)["name"]
    for i, n in ((a, "Vahepealne"), (b_, x), (a, y)):
        assert save(m, i, name=n).status_code == 200
        match(rv, {"name": n})
    assert match(rv, {"name": x})[0]["candidates"][0]["item_id"] == b_


def test_search_finds_estonian_letters_in_any_case(inv):  # noqa: F811
    """F101: SQLite's lower() knows a-z only, so on a local server a search for "Õuna" found nothing."""
    m = inv["m"]
    add(m, "Õunamahl 100%", "l")
    add(m, "Šokolaad")
    for q in ("Õuna", "õuna", "ÕUNA"):
        assert [x["name"] for x in m.get("/api/v1/inventory/items", params={"q": q}).json()] == ["Õunamahl 100%"]
    assert [x["name"] for x in m.get("/api/v1/inventory/items", params={"q": "šOKO"}).json()] == ["Šokolaad"]
    assert [x["name"] for x in m.get("/api/v1/inventory/items", params={"q": "0%"}).json()] == ["Õunamahl 100%"]
    assert m.post("/api/v1/catalog/products", {"sku": "77", "name": "Äädikas", "base_price_cents": 100}).status_code == 201
    assert [x["name"] for x in m.get("/api/v1/catalog/products", params={"q": "äÄd"}).json()] == ["Äädikas"]


# --------------------------------------------------------------- old papers


def numbers(m, **ask):
    r = m.get("/api/v1/inventory/documents", params=ask)
    assert r.status_code == 200, r.text
    return sorted(d["doc_no"] for d in r.json())


def test_old_papers_are_found_by_number_supplier_goods_and_date(inv):  # noqa: F811
    m = inv["m"]
    oil, two = add(m, "Õli", "l"), m.post("/api/v1/inventory/suppliers", {"code": "OLI", "name": "Äri_Õli AS"}).json()["id"]

    def paper(no, sup, goods, day):
        r = m.post("/api/v1/inventory/documents", {"supplier_id": sup, "doc_type": "invoice", "doc_no": no, "doc_date": day,
            "warehouse_id": inv["wh"], "freight_cents": 0,
            "lines": [{"item_id": goods, "qty_micro": KG, "net_cents": 100, "vat_rate_bp": 2400}]})
        assert r.status_code == 201, r.text
        return r.json()["id"]
    paper("AB-1", inv["sup"], inv["potato"], "2026-01-31")
    paper("AB-2", inv["sup"], oil, "2026-02-01")
    gone = paper("CD_3", two, inv["potato"], "2026-02-28")
    assert numbers(m, q="ab") == ["AB-1", "AB-2"] and numbers(m, q="talu") == ["AB-1", "AB-2"]
    assert numbers(m, q="ÕLI") == ["AB-2", "CD_3"]                      # goods on one, the supplier's name on the other
    assert numbers(m, q="_") == ["CD_3"] and numbers(m, q="%") == [] and numbers(m, q="  ") == ["AB-1", "AB-2", "CD_3"]
    assert numbers(m, date_from="2026-02-01") == ["AB-2", "CD_3"] and numbers(m, date_to="2026-02-01") == ["AB-1", "AB-2"]
    assert numbers(m, q="kartul", date_from="2026-02-01", date_to="2026-02-28") == ["CD_3"]
    assert m.post(f"/api/v1/inventory/documents/{gone}/cancel").status_code == 200
    assert numbers(m, q="cd") == [] and numbers(m, q="cd", status="cancelled") == ["CD_3"]
    assert m.get("/api/v1/inventory/documents", params={"date_from": "eile"}).status_code == 422


def test_another_companys_papers_goods_and_suppliers_are_not_found(inv, b):  # noqa: F811
    deliver(inv, "SL-1")
    other = b.as_role("manager")
    for q in ("SL", "Talu", "Kartul"):
        assert numbers(inv["m"], q=q) == ["SL-1"] and numbers(other, q=q) == []


def test_a_note_knows_its_invoice_when_the_list_does_not_hold_it(inv, monkeypatch):  # noqa: F811
    """F102: "invoice missing" was decided from the 200 papers on the screen. With the invoice outside them the
    note said it was missing and offered to add one."""
    m = inv["m"]
    note, lone = deliver(inv, "SL-1"), deliver(inv, "SL-2")
    invoice = deliver(inv, "A-9", doc_type="invoice", matches=note)
    assert {d["id"]: d["linked_no"] for d in m.get("/api/v1/inventory/documents").json()} == {
        note: "A-9", invoice: "SL-1", lone: None}
    assert [(d["doc_no"], d["linked_no"]) for d in m.get("/api/v1/inventory/documents", params={"q": "SL-1"}).json()] == [("SL-1", "A-9")]
    assert [(d["doc_no"], d["linked_no"]) for d in m.get("/api/v1/inventory/documents", params={"q": "A-9"}).json()] == [("A-9", "SL-1")]
    # an old paper beyond the list is still found
    with inv["app"].state.session_factory() as s:
        s.get(SupplierDocument, lone).created_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
        s.commit()
    monkeypatch.setattr(inventory, "LISTED", 2)
    assert len(numbers(m)) == 2 and "SL-2" not in numbers(m) and numbers(m, q="SL-2") == ["SL-2"]


def test_the_office_says_the_same_limit_as_the_server():
    from pathlib import Path
    form = (Path(inventory.__file__).parent / "static/office/inventory.mjs").read_text(encoding="utf-8")
    assert f"const LISTED = {inventory.LISTED};" in form


# --------------------------------------------- the same rules from the other side (PRIME's review of #329)


def batch(m, output, goods):
    return m.post("/api/v1/inventory/recipes", {"output_item_id": output, "valid_from": "2026-01-01", "yield_micro": KG,
                                                "lines": [{"item_id": goods, "qty_micro": KG}]})


def test_bought_goods_get_no_batch_recipe_whichever_comes_first(inv):  # noqa: F811
    m = inv["m"]
    soup = add(m, "Supipõhi", "l", "finished")
    assert save(m, soup, kind="resale").status_code == 200
    r = batch(m, soup, inv["potato"])
    assert r.status_code == 422 and "bought and sold as they are" in r.text
    assert save(m, soup, kind="finished").status_code == 200 and batch(m, soup, inv["potato"]).status_code == 201
    for i, kind in enumerate(("ingredient", "packaging")):                        # half-made goods may be an ingredient
        assert batch(m, add(m, f"Partii {i}", "l", kind), inv["potato"]).status_code == 201


def test_goods_made_in_a_batch_and_sold_directly_become_a_finished_product(inv):  # noqa: F811
    m = inv["m"]
    pie, bottle = add(m, "Pirukas", "pcs"), add(m, "Pudel", "pcs")
    assert batch(m, pie, inv["potato"]).status_code == 201
    for product, goods, kind in (("supp", pie, "finished"), ("supp2", bottle, "resale")):
        r = m.post("/api/v1/inventory/sell-item", {"product_id": inv[product], "item_id": goods, "as_resale": True})
        assert r.status_code == 200 and item(m, goods)["kind"] == kind, r.text


def test_a_batch_recipe_and_a_change_to_bought_goods_at_the_same_moment(inv):  # noqa: F811
    m = inv["m"]
    for i in range(8):
        it = add(m, f"Toode {i}", "l", "finished")
        seen = item(m, it)
        with ThreadPoolExecutor(2) as pool:
            a, b_ = pool.submit(save, m, it, seen, kind="resale"), pool.submit(batch, m, it, inv["potato"])
            assert sorted((a.result().status_code, b_.result().status_code)) in ([200, 422], [201, 422])


def test_one_number_is_one_item_also_when_written_in_other_letters(inv):  # noqa: F811
    m = inv["m"]
    add(m, "Sool", sku="S-2")
    for sku in ("s-2", " S-2 "):
        r = m.post("/api/v1/inventory/items", {"sku": sku, "name": "Suhkur", "kind": "ingredient", "uom": "kg"})
        assert r.status_code == 409 and "an item with this SKU exists" in r.text
    assert m.post("/api/v1/inventory/items", {"sku": "S-3", "name": "Sool", "kind": "ingredient", "uom": "kg"}).status_code == 201
    with ThreadPoolExecutor(4) as pool:
        got = sorted(r.status_code for r in pool.map(lambda x: m.post("/api/v1/inventory/items", {
            "sku": x, "name": f"Kaup {x}", "kind": "ingredient", "uom": "kg"}), ("õx-1", "ÕX-1", "Õx-1", "õX-1")))
    assert got == [201, 409, 409, 409]


def test_numbers_that_already_differ_by_letters_only_are_left_alone(inv):  # noqa: F811
    m = inv["m"]
    one = add(m, "Sool", sku="s-2")
    assert save(m, one, sku="S-2").status_code == 200                              # its own number in other letters
    with inv["app"].state.session_factory() as s:
        s.add(Item(tenant_id="t-a", sku="s-2", name="Suhkur", kind="ingredient", uom="kg"))
        s.commit()
    assert save(m, one, name="Meresool").status_code == 200                        # the old pair is neither merged nor blocked
    assert sorted((x["sku"], x["name"]) for x in m.get("/api/v1/inventory/items", params={"q": "s-2"}).json()) == [
        ("S-2", "Meresool"), ("s-2", "Suhkur")]
